"""Fit the four signed edges of an almost level 3:2 negative."""
import math
from dataclasses import dataclass
from statistics import median
from typing import List, Optional, Tuple

from .geometry import Candidate, DetectionEvaluation, WorkingImage, clamp, percentile
from .profiles import FORMAT_PRESETS
from .scoring import area_score, aspect_score, inside_outside_score, rotated_sampler, symmetry_score, texture_score


def _tip_pitches(image, bottom, h):
    runs, start = [], None
    for x in range(image.width+1):
        if x < image.width and any(image.px(x, image.height-1-d if bottom else d) >= .85
                                   for d in range(image.height//16)):
            if start is None:
                start = x
        elif start is not None:
            if x-start >= h//40:
                runs.append(((x+start)/2, x-start))
            start = None
    for i in range(len(runs)-4):
        tips = runs[i:i+5]
        pitch = (tips[4][0]-tips[0][0])/4
        if (not 4.65 <= h/pitch <= 5.50 or any(not .16 <= n/pitch <= .56 for _, n in tips)
                or any(abs((b-a)/pitch-1) > .05 for (a, _), (b, _) in zip(tips, tips[1:]))):
            continue
        yield pitch


def _tip_spacing_mismatch(image, w, h):
    """Five regular perforation tips can disprove a full gate, never supply one."""
    if h*5 < image.height*4 or w*3 < image.width*2 or w*10 < h*11:
        return False
    return any(not 34.5 <= 4.75*w/pitch <= 37.8 or abs(w/h/1.5-1.) > .035
               for bottom in (False, True) for pitch in _tip_pitches(image, bottom, h))


def _masked_pitch(image, h):
    """Find a 24 mm frame height in hole pitches along the sloping inside of a mask."""
    if not .62 <= h/image.height <= .86:
        return None
    for bottom in (False, True):
        best = None
        def at(x, d):
            return image.px(x, image.height-1-d if bottom else d)

        if sum(at((i*2+1)*image.width//64, 2) < .20 for i in range(32)) < 26:
            continue
        tips = []
        for x in range(image.width):
            d = next((i for i in range(image.height//4) if at(x, i) > .23), 0)
            tips.append(max(at(x, t) for t in range(d, d+max(6, h//70))) if d else 0.)
        for threshold in (.97, .99, .93):
            centers, start = [], None
            for x, v in enumerate(tips+[0.]):
                if v >= threshold:
                    if start is None:
                        start = x
                elif start is not None:
                    if .026 <= (x-start)/h <= .113:
                        centers.append((x+start)/2)
                    start = None
            if not 5 <= len(centers) <= 24:
                continue
            for i, x in enumerate(centers):
                for j in range(i+4, len(centers)):
                    span = centers[j]-x
                    count = round(span/(.195*h))
                    if count < 4 or not 4.65 <= h*count/span <= 5.50:
                        continue
                    pitch = span/count
                    offsets = ((c-x)/pitch for c in centers[i:j+1])
                    hits = sum(abs(u-round(u)) < .095 for u in offsets)
                    if hits >= 5 and hits+1 >= count:
                        best = max(best or (0, 0), (hits, pitch))
        if best:
            return best[1]
    return None


def _missing_margin(image, c):
    """A clipped scan may have no trace of the clear film visible on the other sides."""
    w, h = image.width, image.height
    if (c.right-c.left)*100 < w*95 or (c.bottom-c.top)*100 < h*95:
        return False
    depth = [c.left, c.top, w-c.right, h-c.bottom]
    limit = max(3, h//80)
    if min(depth) > limit:
        return False
    counts = []
    for j, at in enumerate((lambda p, q: image.px(p, q), lambda p, q: image.px(q, p),
                            lambda p, q: image.px(w-1-p, q), lambda p, q: image.px(q, h-1-p))):
        span = h if j % 2 == 0 else w
        n = max(1, min(depth[j], limit))
        counts.append(sum(any(at(p, (i+8)*span//80) >= .40 for p in range(n)) for i in range(64)))
    return sum(n >= 40 for n in counts) == 3 and any(d <= limit and n < 16 for d, n in zip(depth, counts))


def check_strip_sides(image: WorkingImage, c: Candidate):
    """Look for the near end of clear film if a neighbouring frame won the fit."""
    w, h = c.right-c.left, c.bottom-c.top
    if not c.boundary_valid or h < 280 or abs(c.angle_degrees) > 2.5:
        return
    if _missing_margin(image, c) or _tip_spacing_mismatch(image, w, h):
        c.boundary_valid = False
        return
    wrong_width = not 1.44 <= w/h <= 1.56
    if wrong_width and .86 <= w/h <= 1.80 and _masked_pitch(image, h):
        # A verified near-side step below may still repair a wide fit.
        c.boundary_valid = False
    if not 1.40 <= w/h <= 1.70:
        return
    sample = rotated_sampler(image, c.angle_degrees)
    at = (lambda q, d: sample(c.left+d, q), lambda q, d: sample(q, c.top+d),
          lambda q, d: sample(c.right-1-d, q), lambda q, d: sample(q, c.bottom-1-d))

    def span(edge):
        return range(c.top+4, c.bottom-4) if edge % 2 == 0 else range(c.left+4, c.right-4)

    def average(edge, q, d):
        pixel = at[edge]
        return (pixel(q, d)+pixel(q, d+1)+pixel(q, d+2))/3

    def signed(value):
        return clamp(value*150, -1., 1.)

    def step(edge):
        return sum(signed(average(edge, q, -3)-average(edge, q, 0)) for q in span(edge))/len(span(edge))

    sides = [step(0), step(2)]
    side = int(sides[1] < sides[0])
    if sides[side] > -.50:
        return
    if not wrong_width and sides[side] < -.60 and _masked_pitch(image, h):
        c.boundary_valid = False
        return

    def gap(edge):
        values = [average(edge, q, 7) for q in span(edge)]
        base = median(values)
        return base, median(abs(x-base) for x in values), median(at[edge](q, -3) for q in span(edge))

    if sides[1-side] < -.25:
        # A dark holder can also have steps of this sign on both sides.
        for j in (0, 2):
            base, variation, outer = gap(j)
            if base >= .40 and variation < .015 and .2 < outer < base-.07:
                c.boundary_valid = False
                return
        return
    edge = 2*side
    excess = w-int(h*1.5+.5)
    if excess < max(10, h//32):
        return
    base, variation, _ = gap(edge)
    if base < .40 or variation > .012:
        return
    c.boundary_valid = False
    if sides[1-side] < .25 or step(1) < .18 or step(3) < .18:
        return
    # Use the aspect only to restrict the search. Require a localized
    # density change along the length of the edge, including faint areas.
    radius = max(5, h//50)
    peaks = []
    n = len(span(edge))
    for d in range(max(7, excess-radius), excess+radius+1):
        quarters = [0.]*4
        local = drift = 0.
        for i, q in enumerate(span(edge)):
            outside = average(edge, q, d-3)
            delta = outside-average(edge, q, d)
            broad = average(edge, q, d-6)-average(edge, q, d+3)
            quarters[4*i//n] += signed(delta)
            local += signed(1.5*delta-.5*broad)
            drift += abs(outside-base)
        signal, detail = sum(quarters)/n, local/n
        if (drift/n <= .012 and signal >= .13 and detail >= .10
                and sum(s > .01*n for s in quarters) >= 3 and min(quarters) >= -.02*n):
            peaks.append((signal+detail, d))
    if not peaks:
        return
    best, position = max(peaks)
    if any(abs(d-position) > 3 and s > best*.75 for s, d in peaks):
        return
    if side == 0:
        c.left += position+1
    else:
        c.right -= position+1
    c.boundary_valid = True


@dataclass
class _Line:
    base: float
    strength: float
    slope: float
    weight: float
    points: List[Tuple[float, int]]

    def depth(self, slope):
        return math.ceil(percentile([y-slope*x for x, y in self.points], .92))

    def corner_depth(self, tilt, sign, span):
        """Extend the measured slope to the corners beyond the central 80% of rays."""
        projections = [y-sign*tilt*x for x, y in self.points]
        extra = abs(self.slope-tilt)*.10*span
        return min(math.ceil(percentile(projections, .98)+extra), math.ceil(percentile(projections, .92))+1)


class _Strip:
    """Rays run into the picture from the outside of each edge."""
    def __init__(self, image, edge, wide=False, radius=0, window=None):
        w, h = image.width, image.height
        self.size, span = (w, h) if edge % 2 == 0 else (h, w)
        self.start = self.size//10 if wide else 4
        self.end = round(self.size*(.245 if wide else .115))
        # With visible perforations the exposure covers less of the scan.
        # Keep the samples clear of the holes on the two adjacent edges.
        positions = [span*(i+36)//144 if wide else span*(i+9)//90 for i in range(72)]
        if window:
            low, high, self.start, self.end = window
            positions = [low+i*(high-low)//71 for i in range(72)]
        self.along = [q-(span-1)/2 for q in positions]
        at = (lambda d, q: image.px(d, q), lambda d, q: image.px(q, d),
              lambda d, q: image.px(w-1-d, q), lambda d, q: image.px(q, h-1-d))[edge]
        if radius:
            self.rays = [[sum(at(p, v) for v in range(q-radius, q+radius+1))/(2*radius+1)
                          for p in range(self.end+20)] for q in positions]
        else:
            self.rays = [[at(p, q) for p in range(self.end+20)] for q in positions]

    def histogram(self):
        start = self.start if self.start > 4 else 0
        end = self.end if start else self.size//9
        n = end-start
        hist = [0]*101
        for ray in self.rays:
            for y in ray[start:end]:
                hist[round(y*100)] += 1
        return {i: (hist[i-2]+2*hist[i-1]+3*hist[i]+2*hist[i+1]+hist[i+2])/n
                for i in range(40, 98)}

    def fit(self, base, sign, end=None):
        def masked(ray, p):
            return (.62*clamp((ray[p-1]-ray[p])/.035, -1., 1.)
                    + .38*clamp((ray[p-2]-ray[p+1])/.07, -1., 1.))

        start = self.start
        end = self.end if end is None else end
        scores = [[0.]*end for _ in range(7)]
        for ray, x in zip(self.rays, self.along):
            response = [0.]*len(ray)
            for p in range(2, len(ray)-2):
                if base is None:
                    response[p] = masked(ray, p)
                    continue
                outer = (ray[p-2]+ray[p-1])/2
                inner = (ray[p+1]+ray[p+2])/2
                drift = abs(ray[p-2]-base)
                step = 0.
                if outer >= .405 and (outer < .965 or base > .96):
                    step = (.62*clamp((outer-inner)/.045, -1., 1.)
                            + .38*clamp((ray[p-1]-ray[p])/.036, -1., 1.))
                response[p] = (step*clamp((.065-drift)/.05, 0., 1.)
                               - 1.35*clamp((drift-.035)/.06, 0., 1.))
            for i, row in enumerate(scores):
                offset = round(x*(i-3)*.008)
                for p in range(start, end):
                    row[p] += response[max(2, min(len(ray)-3, p+offset))]
        i, pos = max(((i, p) for i in range(7) for p in range(start, end)),
                     key=lambda ip: scores[ip[0]][ip[1]])
        strength = scores[i][pos]/len(self.rays)
        if strength < .15:
            return None
        angle = (i-3)*.008
        points = []
        soft_points, quarters = [], [0]*4
        for i, (ray, x) in enumerate(zip(self.rays, self.along)):
            predicted = pos+round(angle*x)

            def quality(p):
                if base is None:
                    return masked(ray, p)-abs(p-predicted)*.045
                drift = abs(ray[p-2]-base)
                return (clamp(ray[p-1]-ray[p], 0., .08)*clamp((.15-drift)/.085, 0., 1.)
                        - abs(p-predicted)*.012)

            radius = 2 if end < self.end or base is None else 4
            peak = max((max(2, min(len(ray)-3, j)) for j in range(predicted-radius, predicted+radius+1)),
                       key=quality)
            supported = (masked(ray, peak) > .17 if base is None else
                         ray[peak-1]-ray[peak] > .011 and ray[peak-2]-ray[peak+1] > .014)
            if supported:
                points.append((x, peak))
            # On an outer retry only, allow a blurred step spanning the whole edge.
            if end < self.end and base is not None and _faint_response(ray, peak, base) >= .60:
                quarters[i*4//len(self.rays)] += 1
                if not supported:
                    soft_points.append((x, peak))
        if 10 <= len(points) < len(self.rays)//2 and min(quarters) >= len(self.rays)//6:
            points.extend(soft_points)

        for _ in range(2):
            if len(points) < 10:
                return None
            x0 = sum(x for x, _ in points)/len(points)
            y0 = sum(y for _, y in points)/len(points)
            weight = sum((x-x0)**2 for x, _ in points)
            angle = sum((x-x0)*(y-y0) for x, y in points)/weight
            pos = y0-angle*x0
            points = [(x, y) for x, y in points if abs(y-(x*angle+pos)) <= 2.4]
        if len(points) < 10:
            return None
        outside = [ray[max(0, min(len(ray)-1, round(x*angle+pos)-2))]
                   for ray, x in zip(self.rays, self.along)]
        uniform = base is not None
        base = median(outside)
        if uniform and sum(min(abs(y-base), .16) for y in outside)/len(outside) > .038:
            return None
        return _Line(base, strength, angle*sign, weight, points)

    def inner_envelope(self, depth, slope, base):
        """A bowed edge can dip past the fitted line under a soft shadow."""
        limit = self.size//135
        peaks = []
        for ray, x in zip(self.rays, self.along):
            p = depth+round(x*slope)
            if p < 4 or p+limit+2 >= len(ray):
                continue
            for d in range(p-1, p+limit+1):
                if abs(ray[d-1]-base) > .09 or abs(ray[d-2]-base) > .08:
                    break
                if (ray[d-1]-ray[d] > .035 and ray[d-2]-max(ray[d+1], ray[d+2]) > .055):
                    peaks.append(d-p)
                    break
        for offset in range(limit-1, 0, -1):
            if sum(abs(v-offset) <= 1 for v in peaks) >= 16 and sum(v >= offset for v in peaks) >= 12:
                return depth+offset
        return depth

    def has_detail(self, depth, slope):
        values = [ray[max(0, min(len(ray)-1, depth+round(slope*x)))]
                  for ray, x in zip(self.rays, self.along)]
        return percentile(values, .90)-percentile(values, .10) > .06

    def trace(self, tilt, sign):
        """Find a step at the known tilt, including at both ends of a fogged edge."""
        offsets = [round(x*tilt*sign) for x in self.along]
        scores = [0.]*self.end
        for ray, off in zip(self.rays, offsets):
            for p in range(self.start, self.end):
                i = max(4, min(len(ray)-4, p+off))
                scores[p] += (.65*clamp((ray[i-1]-ray[i])/.03, -1., 1.)
                              + .35*clamp((ray[i-2]-ray[i+1])/.06, -1., 1.))
        p = max(range(self.end-1, -1, -1), key=scores.__getitem__)
        strength = scores[p]/len(self.rays)
        if strength < .33:
            return None
        points, levels = [], []
        first = last = 0
        for i, (ray, off) in enumerate(zip(self.rays, offsets)):
            q = p+off
            if q < 4 or q+3 >= len(ray):
                return None
            x = max(range(q+2, q-3, -1),
                    key=lambda a: min(ray[a-1]-ray[a], .08)-.008*abs(a-q))
            levels.append(ray[x-2])
            if ray[x-1]-ray[x] > .021 and ray[x-2]-ray[x+1] > .025:
                points.append((self.along[i], x))
                first += i < len(self.rays)//4
                last += i >= 3*len(self.rays)//4
        if len(points) < 20 or min(first, last) < 4:
            return None
        return _Line(median(levels), strength, tilt, 0., points)


def _perforation_rows(image):
    """Check horizontal 35mm geometry using both hole pitch and row spacing."""
    w, h = image.width, image.height
    centers = []
    for bottom in (False, True):
        hits = []
        for d in range(h//32, h//5, 4):
            y = h-1-d if bottom else d
            start = None
            runs = []
            for x, v in enumerate(image.luma[y*w:(y+1)*w]):
                if v >= .95:
                    if start is None:
                        start = x
                elif start is not None:
                    if .018*w <= x-start <= .06*w:
                        runs.append(start)
                    start = None
            if len(runs) < 5:
                continue
            periods = [b-a for a, b in zip(runs, runs[1:])]
            pitch = median(periods)
            if .065*w <= pitch <= .105*w and all(abs(v/pitch-1) <= .18 for v in periods):
                hits.append((y, pitch))
        if len(hits) < 3:
            return None
        centers.append(tuple(median(vals) for vals in zip(*hits)))
    (top, a), (bottom, b) = centers
    scale = (bottom-top)/29.02
    if abs(a/b-1) > .10 or abs(4.75*scale/((a+b)/2)-1) > .08:
        return None
    low, high = top+2*scale, bottom-2*scale
    # Estimate clear film in the two narrow strips bordering the holes.
    sample = [image.px(x, y) for d in (2, 3, 4)
              for y in (int(low)-d, int(high)+d) for x in range(w//4, 3*w//4, 3)]
    return low, high, scale, median(sample)


def _faint_response(ray, p, base):
    if p < 3 or p+2 >= len(ray):
        return 0.
    drift = abs(ray[p-2]-base)
    step = (.78*clamp((ray[p-2]-ray[p+2])/.019, -1., 1.)
            + .22*clamp((ray[p-1]-ray[p])/.015, -1., 1.))
    return step*clamp((.056-drift)/.037, 0., 1.) - .18*clamp((drift-.024)/.044, 0., 1.)


def _end_margins(strips, base, c):
    """Check continuous clear film just beyond both measured short edges."""
    tilt = math.tan(math.radians(c.angle_degrees))
    for j, depth, slope in ((0, c.left, tilt), (2, strips[2].size-c.right, -tilt)):
        count = 0
        for ray, x in zip(strips[j].rays, strips[j].along):
            p = depth + round(slope*x)
            if 10 <= p <= len(ray):
                band = ray[p-10:p-3]
                count += all(abs(v-base) < .035 for v in band) and max(band)-min(band) < .025
        if count < 60:
            return False
    return True


def _faint_gate(image, strips, base, limit, partial):
    """Accumulate faint signed steps inside two dark holder rails."""
    end = False
    for j, strip in enumerate(strips):
        support = 0
        for ray in strip.rays:
            outside = sum(ray[:3])/3
            if j % 2 == 0:
                support += abs(outside-base) < .05
            elif outside < base-.14:
                support += sum(abs(v-base) < .035 for v in ray[4:32]) >= 4
        if support < 40 and j % 2 == 0:
            end = True
        elif support < 40 and (support < 24
                               or not any(_tip_pitches(image, j == 3, image.height*94//100))):
            return None

    if end:
        if not partial or not any(
                sum(sum(ray[:3])/3 >= max(.94, base+.06) for ray in strips[j].rays) >= 48
                for j in (0, 2)):
            return None
        hit = _fit_faint_gate(image, strips, base, limit)
        return hit if hit and _end_margins(strips, base, hit.best) else None

    first = _fit_faint_gate(image, strips, base, limit)
    if first:
        return first
    # Average along the edge to avoid locking onto grain at the sample
    # locations. Both scales must agree, including at the weakest edge.
    retry = []
    for radius in (1, 3):
        pooled = [_Strip(image, j, radius=radius) for j in range(4)]
        hit = _fit_faint_gate(image, pooled, base, limit)
        if not hit:
            return None
        retry.append(hit)
    a, b = [hit.best for hit in retry]
    if (abs(a.angle_degrees-b.angle_degrees) > .35 or
            max(abs(a.left-b.left), abs(a.right-b.right), abs(a.top-b.top),
                abs(a.bottom-b.bottom)) > image.height//100):
        return None
    return min(retry, key=lambda hit: hit.best.confidence)


def _clearer_outside(strip, near, far, tilt, base):
    """Is there picture detail between a clear outer step and a strong inner line?"""
    def samples(p):
        values = [ray[max(0, p+round(x*tilt)-d)] for ray, x in zip(strip.rays, strip.along)
                  for d in range(2, 7)]
        mean = sum(values)/len(values)
        return mean, sum((v-mean)**2 for v in values)/len(values)
    outer, variance = samples(near)
    inner, detail = samples(far)
    return (abs(outer-base) <= .025 and variance <= .013**2 and outer > inner+.002
            and detail >= max(.008**2, 2*variance))


def _fit_faint_gate(image, strips, base, limit):
    w, h = image.width, image.height
    tilts = [i*.003 for i in range(-8, 9)]
    signs = [1, -1, -1, 1]
    scores = []
    for strip, sign in zip(strips, signs):
        rows = [[0.]*round(strip.size*.08) for _ in tilts]
        for ray, x in zip(strip.rays, strip.along):
            response = [_faint_response(ray, p, base) for p in range(len(ray))]
            for tilt, row in zip(tilts, rows):
                offset = round(tilt*sign*x)
                for p in range(4, len(row)):
                    if 0 <= p+offset < len(ray):
                        row[p] += response[p+offset]/72
        scores.append(rows)
    joint = [sum(min(.55, max(s[i])) for s in scores) for i in range(len(tilts))]
    theta = tilts[max(reversed(range(len(tilts))), key=joint.__getitem__)]
    angle = round(math.degrees(math.atan(theta)), 2)
    if abs(theta) > .022 or abs(angle) > abs(limit):
        return None

    def best(j, expected=None, end=None):
        winner = (0, 0., -1.)
        maximum = -1.
        weight, freedom = (7., .004) if expected is None else (5., .006)
        for tilt, row in zip(tilts, scores[j]):
            penalty = weight*max(0., abs(tilt-theta)-freedom)
            for p in range(4, len(row) if end is None else end):
                if expected is not None and abs(p-expected) > h*.010:
                    continue
                if row[p]-penalty > maximum:
                    maximum = row[p]-penalty
                    winner = (p, tilt, row[p])
        return winner

    edges = [best(j) for j in range(4)]
    # A strong scene line and an incorrect top or bottom can still form
    # a convincing 3:2 rectangle. Check the actual film outside it first.
    for j in (0, 2):
        p = edges[j][0]
        earlier = best(j, end=p-w//100)
        if earlier[2] >= .16 and _clearer_outside(strips[j], earlier[0], p, signs[j]*theta, base):
            edges[j] = earlier
    fw, fh = w-edges[0][0]-edges[2][0], h-edges[1][0]-edges[3][0]
    if fw < 1.48*fh:
        # A stronger vertical scene line may obscure a faint outer edge.
        alternative = None
        for j in (0, 2):
            earlier = best(j, w-edges[2-j][0]-1.5*fh)
            if earlier[0]+w//100 < edges[j][0] and earlier[2] >= .20:
                if alternative:
                    return None
                alternative = j, earlier
        if alternative:
            j, earlier = alternative
            edges[j] = earlier
    weak = min(range(4), key=lambda j: edges[j][2])
    fw, fh = w-edges[0][0]-edges[2][0], h-edges[1][0]-edges[3][0]
    # Constrain the weakest edge but require a real step there too.
    if abs(fw/fh-1.5) > .02 or edges[weak][2] < .25:
        expected = w-edges[2-weak][0]-fh*1.5 if weak % 2 == 0 else h-edges[4-weak][0]-fw/1.5
        edges[weak] = best(weak, expected)
    strengths = sorted(e[2] for e in edges)
    if any(v < floor for v, floor in zip(strengths, [.085, .12, .20, .29])):
        return None
    # Check the measured gate before the extra allowance for bowed film.
    measured_w = w-edges[0][0]-edges[2][0]
    measured_h = h-edges[1][0]-edges[3][0]
    if abs(measured_w/measured_h/1.5-1.) > .016:
        return None
    depth = []
    total = 0
    clearance = [0]*4
    for j, (p, tilt, strength) in enumerate(edges):
        strip = strips[j]
        diff = abs(tilt-theta)
        if diff > .013:
            return None
        count = sum(_faint_response(ray, p+round(tilt*signs[j]*x), base) > .20
                    for ray, x in zip(strip.rays, strip.along))
        if count < 14:
            return None
        total += count
        span = h if j % 2 == 0 else w
        bound = p+math.ceil(.35+.5*span*min(diff, .006))
        # Compensate for corner uncertainty on diverging long edges.
        if j % 2 == 1 and diff > .0045:
            clearance[j] = bound+1+int(strength < .12)
        intercepts = []
        for ray, x in zip(strip.rays, strip.along):
            q = max(0, p+round(tilt*signs[j]*x))

            def quality(d):
                return (.6*clamp((ray[d-1]-ray[d])/.01, -1., 1.)
                        + .4*_faint_response(ray, d, base)-.04*abs(d-q))

            depth_range = range(min(q+4, len(ray)-3), max(3, q-4)-1, -1)
            d = max(depth_range, key=quality, default=None)
            if d is not None and quality(d) > .14 and _faint_response(ray, d, base) > .10:
                intercepts.append(d-theta*signs[j]*x)
        if len(intercepts) >= 14:
            padded = [intercepts[0]]*2 + intercepts + [intercepts[-1]]*2
            smooth = [median(padded[i:i+5]) for i in range(len(intercepts))]
            bound = max(bound, math.ceil(percentile(smooth, .92)+.75))
        depth.append(bound)
    l, t, r, b = depth
    fw, fh = w-l-r, h-t-b
    if not (.86 <= fw/w <= .965 and .86 <= fh/h <= .965 and abs(fw/fh/1.5-1.) <= .024):
        return None
    depth = [max(bound, extra) for bound, extra in zip(depth, clearance)]
    return _gate_evaluation(image, depth, angle, sum(strengths)/4, total/(4*72), strengths[0])


def _masked_negative(image, limit):
    """Use one interrupted row of tips for scale, then find four real boundaries."""
    w, h = image.width, image.height

    def rail(bottom):
        def at(x, d):
            return image.px(x, h-1-d if bottom else d)

        cols = [w*(i+8)//80 for i in range(64)]
        if sum(at(x, 2) < .20 for x in cols) < 48:
            return None
        return int(median(next((d for d in range(h//4) if at(x, d) > .23), 0) for x in cols))

    top, bottom = rail(False), rail(True)
    if top is None or bottom is None:
        return None
    clear = h-top-bottom
    if not .67 <= clear/h <= .89:
        return None
    pitch = _masked_pitch(image, clear*935//1000)
    if not pitch:
        return None
    expected = pitch*24/4.75
    if not .83 <= expected/clear <= 1.03:
        return None
    signs = [1, -1, -1, 1]

    def fit(j, low, high, start, end):
        if end < 10 or start >= end or high <= low:
            return None
        line = _Strip(image, j, window=(low, high, start, end)).fit(None, signs[j])
        return line if line and line.strength >= .30 and len(line.points) >= 43 else None

    span = int(min(w*.37, w-.91*expected*1.5))
    pad = clear*15//100
    a, c = [fit(j, top+pad, h-bottom-pad, 3, span) for j in (0, 2)]
    if not a or not c:
        return None
    def midpoint(line):
        return round(median(y for x, y in line.points))

    if not 34.3 <= (w-midpoint(a)-midpoint(c))*4.75/pitch <= 37.7:
        def retry(j, line):
            gap = w-midpoint(line)
            start = max(3, int(gap-37.7*pitch/4.75))
            end = min(span, int(gap-34.3*pitch/4.75)+1)
            return fit(j, top+pad, h-bottom-pad, start, end)

        left, right = retry(0, c), retry(2, a)
        if bool(left) == bool(right):
            return None
        a, c = left or a, right or c
    l, r = midpoint(a), w-midpoint(c)
    pad = (r-l)*8//100
    b, d = [fit(j, l+pad, r-pad, max(3, offset-2), offset+h*8//100) for j, offset in ((1, top), (3, bottom))]
    if not b or not d:
        return None
    lines = [a, b, c, d]
    tilt = sum(e.weight*e.slope for e in lines)/sum(e.weight for e in lines)
    angle = round(math.degrees(math.atan(tilt)), 2)
    strength = sum(e.strength for e in lines)/4
    if strength < .58 or abs(angle) > abs(limit) or any(abs(e.slope-tilt) > .011 for e in lines):
        return None
    l, t, r, b = [median(y-x*tilt*sign for x, y in line.points) for line, sign in zip(lines, signs)]
    fw, fh = w-l-r, h-t-b
    if not 34.3 <= fw*4.75/pitch <= 37.7 or abs(fw/fh/1.5-1.) > .012:
        return None
    if strength < .65 and (abs(fw/(1.5*expected)-1) > .01 or abs(fh/expected-1) > .01
                           or any(e.strength < .36 or len(e.points) < 48 for e in lines)):
        return None
    depth = [line.corner_depth(tilt, sign, int(span))
             for line, sign, span in zip(lines, signs, (fh, fw, fh, fw))]
    support = sum(len(e.points) for e in lines)/(4*72)
    return _gate_evaluation(image, depth, angle, strength, support, min(e.strength for e in lines))


def close_negative(image: WorkingImage, limit: float) -> Optional[DetectionEvaluation]:
    w, h = image.width, image.height
    if w < 600 or h < 350 or not 1.35 <= w/h <= 1.7:
        return None
    rows = _perforation_rows(image)
    if not rows:
        hit = _masked_negative(image, limit)
        if hit:
            return hit
    strips = [_Strip(image, j, rows is not None) for j in range(4)]
    if not rows:
        # Clear film clipped almost to white on three or more sides.
        margins = sorted(median(sum(ray[:3])/3 for ray in s.rays) for s in strips)
        if margins[1] > .96:
            hit = _fit_close_gate(image, limit, strips, None, [median(margins)]*4, True)
            if hit:
                return hit
    # Brightest substantial luma peak shared by at least three sides.
    hist = [s.histogram() for s in strips]
    peaks = {i: sorted(row[i] for row in hist)[1] for i in range(40, 98)}
    minimum = .2*max(peaks[i] for i in range(41, 97))
    base = max((i for i in range(41, 97) if peaks[i] >= minimum and
                peaks[i-1] <= peaks[i] >= peaks[i+1]), default=0)/100
    if rows:
        base = rows[3]
    if not .40 <= base <= .965:
        return None
    bases = []
    for strip, levels in zip(strips, hist):
        # Near the ends of the strip the light source may be less even.
        reference = base
        if rows and strip.size == w:
            reference = max((i for i in levels if abs(i/100-base) <= .09), key=levels.get)/100
        bases.append(reference)
    return _fit_close_gate(image, limit, strips, rows, bases, False)


def _remeasure_sky(strips, lines, base):
    """A pale sky can pull the histogram below the measured clear film."""
    j = next((i for i in (1, 3) if lines[i].strength < .25), None)
    if j is None:
        return False
    other = [e for i, e in enumerate(lines) if i != j]
    if any(e.strength < .45 or len(e.points) < 60 for e in other):
        return False
    level = median(e.base for e in other)
    low, high = min(e.slope for e in other), max(e.slope for e in other)
    if not .01 <= level-base <= .05 or high-low > .005:
        return False
    sign = -1 if j == 1 else 1
    line = strips[j].fit(level, sign)
    slope = sign * (low+high)/2
    if (not line or line.strength < .45 or len(line.points) < 60
            or max(high, line.slope)-min(low, line.slope) > .005
            or abs(line.depth(slope)-lines[j].depth(slope)) > strips[j].size//100):
        return False
    lines[j] = line
    return True


def _fit_close_gate(image, limit, strips, rows, bases, bright):
    w, h = image.width, image.height
    base = bases[1]
    signs = [1, -1, -1, 1]
    lines = [strip.fit(b, sign) for strip, sign, b in zip(strips, signs, bases)]
    partial = None in lines
    if bright and (partial or any(e.base < .94 or e.strength < .48 or len(e.points) < 44 for e in lines)):
        return None
    def consistent():
        # A pale sky can leave weak but well-aligned steps on nearly every ray.
        slopes = [e.slope for e in lines]
        return (all(len(e.points) >= 60 and e.strength >= .18 for e in lines)
                and sum(e.strength >= .45 for e in lines) >= 3
                and max(slopes) - min(slopes) <= .005)

    if not rows and (partial or (any(e.strength < .25 for e in lines) and not consistent()
                                and not _remeasure_sky(strips, lines, base))):
        hit = _faint_gate(image, strips, base, limit, partial)
        if hit:
            return hit
    if partial:
        if rows or any(not lines[j] and not lines[j+2] for j in (0, 1)):
            return None
        clear = [e for e in lines if e]
        tilt = sum(e.weight*e.slope for e in clear)/sum(e.weight for e in clear)
        if abs(tilt) > .022 or any(len(e.points) < 40 or e.strength < .25
                                  or abs(e.slope-tilt) > .005 for e in clear):
            return None
        lines = [e or strip.trace(tilt, sign) for e, strip, sign in zip(lines, strips, signs)]
        if None in lines:
            return None

    def geometry():
        tilt = sum(e.weight*e.slope for e in lines)/sum(e.weight for e in lines)
        return tilt, [e.depth(sign*tilt) for e, sign in zip(lines, signs)]

    # A pale sky can have a weaker edge than a parallel wall. Verify
    # clear film outside the first step and real detail before the wall.
    if not partial and not bright and not rows and any(lines[j].base < base-.014 for j in (0, 2)):
        tilt, d = geometry()
        l, t, r, b = d
        if abs(tilt) > .022 or l+r >= w or t+b >= h:
            return None
        missing = (h-t-b)*1.5-(w-l-r)
        if 6 <= missing <= w*.02:
            for j in (0, 2):
                if lines[j].base >= base-.014 or d[j] < 12:
                    continue
                strip, sign = strips[j], signs[j]
                outer = strip.fit(base, sign, min(d[j]-5, strip.end))
                if not outer:
                    continue
                depth = outer.depth(tilt*sign)
                if (abs(outer.base-base) < .012 and outer.base > lines[j].base+.012
                        and outer.strength >= .30 and len(outer.points) >= len(strip.rays)//2
                        and abs(outer.slope-tilt) <= .006 and depth+6 <= d[j]
                        and abs(d[j]-depth-missing) <= 3 and strip.has_detail(depth+4, tilt*sign)):
                    lines[j] = outer
                    break
    bases = sorted(e.base for e in lines)
    if partial and (bases[0] >= base-.1 or abs(bases[2]-base) > .052):
        return None
    if bases[3]-bases[int(partial)] > (.09 if rows else .052) or sum(len(e.points) >= 20 for e in lines) < 3:
        return None
    tilt, (l, t, r, b) = geometry()
    angle = round(math.degrees(math.atan(tilt)), 2)
    error = max(abs(e.slope-tilt) for e in lines)
    if abs(tilt) > .022 or abs(angle) > abs(limit) or error > .015:
        return None
    fw, fh = w-l-r, h-t-b
    if rows:
        low, high, scale, _ = rows
        if not (35 <= fw/scale <= 37.5 and max(abs(t-low), abs(h-b-high)) <= .75*scale):
            return None
    elif bright:
        # Ensure picture detail starts immediately inside the white
        # transition, ruling out a second border of flat, clear film.
        textured = sum(s.has_detail(d+3, sign*tilt) for s, d, sign in zip(strips, (l, t, r, b), signs))
        if not (textured >= 2 and abs(fw/fh/1.5-1.) < .01 and error <= .007
                and .94 <= fw/w <= .98 and .94 <= fh/h <= .98):
            return None
    elif not (.78 <= fw/w <= .965 and .78 <= fh/h <= .965):
        textured = sum(s.has_detail(d+3, sign*tilt) for s, d, sign in zip(strips, (l, t, r, b), signs))
        if (partial or base+.065 >= 1 or not (.95 <= fw/w <= .99 and .95 <= fh/h <= .99)
                or abs(fw/fh/1.5-1.) >= .012 or error > .008 or textured < 2
                or any(len(e.points) < 32 for e in lines) or sum(e.strength >= .40 for e in lines) < 3):
            return None
        l, t, r, b = [line.corner_depth(tilt, sign, span)
                      for line, sign, span in zip(lines, signs, (h, w, h, w))]
    aspect_error = abs(fw/fh/1.5-1.)
    if aspect_error >= (.008 if partial else .018) or (min(len(e.points) for e in lines) < 14
                               and (aspect_error > .008 or error > .006)):
        return None
    t = strips[1].inner_envelope(t, -tilt, lines[1].base)
    b = strips[3].inner_envelope(b, tilt, lines[3].base)
    return _gate_evaluation(image, (l, t, r, b), angle, sum(e.strength for e in lines)/4,
                            sum(len(e.points) for e in lines)/(4*72), min(e.strength for e in lines))


def _gate_evaluation(image, depth, angle, strength, support, continuity):
    w, h = image.width, image.height
    l, t, r, b = depth
    fw, fh = w-l-r, h-t-b
    bounds = (l, t, w-r, h-b)
    texture = texture_score(image, *bounds)
    if texture < .05:
        return None
    preset = FORMAT_PRESETS["35mm"]
    aspect = aspect_score(fw, fh, preset)
    center = max(0., 1. - math.hypot((l-r)/w, (t-b)/h)/.85)
    confidence = .35*aspect+.20*center+.20*strength+.15*support+.10*continuity
    best = Candidate(*bounds, angle, confidence, strength, aspect, center,
                     area_score(fw*fh/(w*h), preset), texture, symmetry_score(*bounds, w, h),
                     inside_outside_score(image, *bounds), support, continuity)
    return DetectionEvaluation(best, 1, [best], 1)
