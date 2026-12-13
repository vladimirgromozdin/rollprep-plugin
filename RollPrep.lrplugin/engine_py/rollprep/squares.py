"""Find a square exposure between two clear film gaps on a wider scan."""
import math
from statistics import median
from typing import Optional

from .geometry import Candidate, DetectionEvaluation, WorkingImage, clamp, percentile
from .profiles import FORMAT_PRESETS
from .scoring import area_score, aspect_score, inside_outside_score, rotated_sampler, symmetry_score, texture_score


def _rail(image, bottom, open_strip=False):
    """Fit the black horizontal edge of the holder, ignoring scene detail."""
    hit = _fit_rail(image, bottom, open_strip, False)
    if not hit and not open_strip:
        hit = _fit_rail(image, bottom, open_strip, True)
    return hit


def _fit_rail(image, bottom, open_strip, shadow):
    w, h = image.width, image.height
    points = []
    rim = 0
    for i in range(48):
        x = w * (49 + i * 2) // 192

        def pixel(depth):
            return image.px(x, h - 1 - depth if bottom else depth)

        if shadow:
            # A dense negative can meet a black rail in a gradual ramp.
            if max(pixel(0), pixel(1)) < .05:
                depth = next((d for d in range(2, h//14)
                              if min(pixel(d), pixel(d+1)) > .08), None)
                if depth and pixel(depth) < .30:
                    points.append((x, depth+1.5))
            continue
        rim += max(pixel(1), pixel(2)) - pixel(0) > .07
        if pixel(0) >= .30:
            continue
        # A soft rail occupies more pixels on a large preview.
        d = math.ceil(h/600)
        strength, edge = max((pixel(y+d) - pixel(y-d), y) for y in range(d, h//9)
                             if not open_strip or pixel(y-d) < .33)
        ramp = (edge >= 3*d and pixel(edge-3*d) < .12
                and pixel(edge-3*d) < pixel(edge-2*d) < pixel(edge-d) < .5)
        if strength > .10 and (pixel(edge-d) < .33 or ramp):
            points.append((x, edge + .5))
    # Compare medians on either side. A dust spot can move a few rays.
    left = [(x, y) for x, y in points if x < w//2]
    right = [(x, y) for x, y in points if x >= w//2]
    if rim >= 20:
        return 2., 0., rim/48
    if min(len(left), len(right)) < 10 or len(points) < 30:
        return None
    dx, dy = [median(p[j] for p in right) - median(p[j] for p in left) for j in (0, 1)]
    slope = dy / dx
    intercepts = [y - slope * (x-w/2) for x, y in points]
    center = median(intercepts)
    inliers = sum(abs(v - center) <= max(2, h*.008) for v in intercepts)
    if abs(slope) > .045 or inliers < (36 if shadow else 30):
        return None
    return center, slope, inliers / 48


def _gaps(image, right, rail=0., uneven=False, middle=False):
    """A clear inter-frame gap is bright and flat just outside the image."""
    w, h = image.width, image.height
    d = max(3, round(h*.006))
    margin = h//4 if middle else h//11
    ys = range(margin, h-margin, max(1, h//96))
    n = len(ys)
    turns = abs(rail)*h > 2*d
    shifts = [round(rail*(y-h/2)) if turns else 0 for y in ys]
    peaks = []
    for p in range(max(3*d+1, w//40), w*41//100):
        def column(x):
            offset = w-1-x if right else x
            return [image.luma[y*w+max(0, min(w-1, offset+shift))] for y, shift in zip(ys, shifts)]
        outer = column(p-2*d)
        base = sum(outer)/n
        if base < .42:
            continue
        spread = sum(abs(v-base) for v in outer)/n
        drift = sum(abs(v-u) for v, u in zip(column(p-3*d), outer))/n
        shaded = spread > .022 or drift > .021
        if shaded and (not uneven or spread > .075 or drift > .023):
            continue
        # The clipped responses let a faint but consistent step beat an
        # isolated high-contrast feature in a nearly uniform sky.
        steps = [a+b-c-e for a, b, c, e in zip(
            column(p-d-1), column(p-d), column(p+d-1), column(p+d))]
        wide = sum(clamp(step/.05, -1., 1.) for step in steps)
        fine = sum(clamp((a-b)/.018, -1., 1.) for a, b in zip(column(p-1), column(p)))
        score = (.78*wide + .22*fine)/n
        support = sum(step > .003 for step in steps)
        faint = score > .09 and spread < .005 and drift < .003 and support >= .6*n
        if shaded:
            if score < .68 or support < .85*n:
                continue
            base = percentile(outer, .8)
        if score > .115 or faint or (middle and score > .035):
            peaks.append((score, w-p if right else p, base))
    chosen = []
    for peak in sorted(peaks, reverse=True):
        if all(abs(peak[1]-p[1]) >= 2*d for p in chosen):
            chosen.append(peak)
    return chosen


def _middle_step(image, x, right):
    """Reject gradual vignetting even if the clear film matches the far gap."""
    h = image.height
    d = round(h/136)
    rows = range(h//4, h-h//4)
    n = len(rows)
    support = [0.]*4
    sign = -1 if right else 1
    for i, y in enumerate(rows):
        def avg(start):
            return sum(image.px(p, y) for p in range(start, start+d))*255/d
        near, wide = avg(x-d)-avg(x), avg(x-2*d)-avg(x+d)
        support[4*i//n] += clamp(sign*(1.5*near-.5*wide), -2., 2.)*4/n
    return sum(support) >= 1. and sum(s > .1 for s in support) >= 3 and min(support) >= -.18


def _shaded_pair(image, rail, height, middle):
    """Require two strong full-height edges or a localized faint step."""
    pairs = []
    rights = _gaps(image, True, rail, uneven=not middle, middle=middle)
    for sl, left, a in _gaps(image, False, rail, uneven=not middle, middle=middle):
        for sr, right, b in rights:
            error = abs((right-left)/height-1.)
            supported = (max(sl, sr) >= .60 and min(sl, sr) <= .40) if middle else min(sl, sr) >= .85
            if (error > .012 or min(a, b) < .85 or abs(a-b) > .03
                    or not supported
                    or not _middle_step(image, left, False) or not _middle_step(image, right, True)):
                continue
            reserve = image.height//125 if middle else 0
            l, r = (left+reserve, right) if sl < sr else (left, right-reserve)
            pairs.append(((sl+sr)/2-5*error, l, r, sl, sr, (a+b)/2))
    return pairs if len(pairs) == 1 else []


def _faded_gaps(image, right, rail):
    """Measure a sub-level step on a nearly transparent strip along its tilt."""
    w, h = image.width, image.height
    d, limit = round(h/136), w*36//100
    rows = range(h//10, h-h//10)
    n = len(rows)
    offsets = [y*w + (w-1 if right else 0) + round(rail*(y-h/2)) for y in rows]
    sign = -1 if right else 1
    profile = [0.]*(limit+2*d)
    for off in offsets:
        for x in range(w//20-2*d, len(profile)):
            profile[x] += image.luma[off+sign*x]*255/n
    hits = []
    for p in range(w//20, limit):
        mean = (sum(profile[p-d:p])-sum(profile[p:p+d])) / d
        if not .14 <= mean < 1.8 or sum(profile[p-2*d:p-d]) < 120*d:
            continue
        quarters = [0.]*4
        total = energy = local = wide = base = base_sq = 0.
        for i, off in enumerate(offsets):
            def avg(start):
                return sum(image.luma[off+sign*x]*255 for x in range(start, start+d))/d
            outside = avg(p-2*d)
            a, b = avg(p-d)-avg(p), outside-avg(p+d)
            step = clamp(a, -3., 3.)
            total += step
            energy += step*step
            quarters[4*i//n] += step*4/n
            # A linear change in illumination cancels in this comparison.
            local += clamp(1.5*a-.5*b, -2., 2.)
            wide += clamp(b, -3., 3.)
            base += outside
            base_sq += outside*outside
        base /= n
        mu = total/n
        noise = math.sqrt(max(.65**2, energy/n-mu*mu))
        score = mu*math.sqrt(n)/noise
        if (mu >= .145 and local >= .14*n and wide >= -.10*n and score >= 3.65
                and base_sq/n-base*base <= 2.2**2 and min(quarters) >= -.04
                and sum(q > .06 for q in quarters) >= 3):
            hits.append((score, w-p if right else p, base/255))
    peaks = []
    for hit in sorted(hits, key=lambda x: -x[0]):
        if all(abs(hit[1]-p[1]) > 2*d for p in peaks):
            peaks.append(hit)
    return peaks


def _faded_pair(image, rail, height):
    """Require a unique match to both rails, with steps on both sides."""
    pairs = []
    rights = _faded_gaps(image, True, rail)
    for sl, left, a in _faded_gaps(image, False, rail):
        for sr, right, b in rights:
            error = abs((right-left)/height-1.)
            if max(sl, sr) < 6 or abs(a-b) > 2.2/255 or error > .012:
                continue
            l, r = min(.75, sl/12), min(.75, sr/12)
            pairs.append(((l+r)/2-5*error, left, right, l, r, (a+b)/2))
    return pairs if len(pairs) == 1 else []


def _gap_slope(image, x, direction):
    # Film can be skewed inside a level holder. Fit matching transitions
    # along each gap, with the opposite polarities of left and right.
    h = image.height
    radius = max(4, h//80)
    points = []
    for y in range(h//10, h-h//10, max(1, h//80)):
        strength, p = max(((image.px(i-1, y) - image.px(i, y))*direction, i)
                          for i in range(x-radius, x+radius+1))
        if strength > .016:
            points.append((y, p))
    if len(points) < 28:
        return None
    cy, cx = [sum(p[j] for p in points) / len(points) for j in (0, 1)]
    if abs(cy/h-.5) > .18:
        return None
    slope = sum((y-cy)*(p-cx) for y, p in points) / sum((y-cy)**2 for y, p in points)
    residuals = [abs(p-cx-slope*(y-cy)) for y, p in points]
    inliers = sum(v <= 2 for v in residuals)
    if inliers < .75*len(points):
        return None
    return slope, inliers >= 56 and sum(residuals)/len(points) < .5


def _detail_gap(image, left, right, flip):
    """Find a soft, straight exposure step immediately before high contrast detail."""
    w, h = image.width, image.height
    radius = h//80
    if h < 400 or min(left, w-right) < 3*radius or right-left < h//2:
        return None
    edge, other = (w-right, w-left) if flip else (left, right)

    def sample(x, y):
        x = w-1-x if flip else x
        return sum(image.px(x, p) for p in range(y-2, y+3))/5

    rows = [h*i//124 for i in range(12, 112)]
    points, bases = [], []
    for y in rows:
        clear = [sample(edge-radius-4+k, y) for k in range(5)]
        base = sum(clear)/5
        bases.append(base)
        if base < .42 or sum((v-base)**2 for v in clear) > 5*.012**2:
            continue
        a, b = clear[-1], sample(edge-radius+1, y)
        for x in range(edge-radius+1, edge+radius+1):
            c = sample(x+1, y)
            if max(b, c) < base-.028:
                offset = (b-c+a-base)/(base-c)
                points.append((y+.5-h/2, x-edge+offset))
                break
            a, b = b, c
    mean = sum(bases)/100
    if len(points)<56 or sum((b-mean)**2 for b in bases)>100*.012**2:
        return None

    def fit(points):
        n = len(points)
        cy, cx = [sum(p[j] for p in points)/n for j in (0, 1)]
        variance = sum((y-cy)**2 for y, x in points)/n
        slope = sum((y-cy)*(x-cx) for y, x in points)/(n*variance)
        return cx-slope*cy, slope, cy, variance

    center, slope, _, _ = fit(points)
    points = [(y, x) for y, x in points if abs(x-center-slope*y) <= 1.25]
    if len(points)<56:
        return None
    center, slope, cy, variance = fit(points)
    if (abs(center)>1.5 or abs(slope)>.02 or abs(cy)>.1*h or math.sqrt(variance)<.125*h
            or sum(abs(x-center-slope*y)>.55 for y, x in points)*10>len(points)):
        return None

    def contrast(x):
        values = [sample(round(x+(y+.5-h/2)*slope), y) for y in rows]
        return sum(abs(a-b) for a, b in zip(values, values[1:]))

    detail = max(contrast(edge+d+center) for d in range(3, h//100+1))
    if (detail < 3.5 or detail < 1.65*max(contrast(edge+d+center) for d in range(3))
            or detail < 3*max(contrast(other-1-d) for d in range(h//100+1))):
        return None
    return flip, -slope if flip else slope, max(0, math.ceil(center+.25))


def square_detail(image, left, right):
    return _detail_gap(image, left, right, False) or _detail_gap(image, left, right, True)


def _narrow_gap(image, other, height, rail, direction):
    """Verify both transitions across a narrow gap opposite a clear one."""
    w, h = image.width, image.height
    score, position, base = other
    if score < .45:
        return []
    expected = position - direction * math.floor(height + .5)
    radius = int(height*.022)
    slope = _gap_slope(image, position, -direction)
    slope = rail if slope is None else (rail+slope[0])/2
    best = None
    for x in range(max(w//20, expected-radius), min(w-w//20, expected+radius)+1):
        rise = drop = near = 0
        total = step = matched = 0.
        for i in range(64):
            y = h*(i+8)//80
            shift = slope*(y-h/2)
            p = x + int(math.copysign(math.floor(abs(shift)+.5), shift)) - (direction < 0)

            def at(d):
                return image.px(max(0, min(w-1, p + direction*d)), y)

            crest = max(at(-1), at(-2))
            total += crest
            if abs(crest-base) <= .085:
                matched += crest
                near += 1
                rise += crest-at(-7) > .035
                drop += crest-at(2) > .021
                step += clamp((at(-1)-at(0))/.04, -1., 1.)
        if near < 42 or rise < 16 or drop < 16:
            continue
        if abs(total/64-base) > .055 and (near < 48 or abs(matched/near-base) > .025):
            continue
        score = (rise + drop + near + step)/256
        if best is None or score > best[0]:
            best = (score, x, matched/near)
    return [best] if best else []


def damaged_end(image: WorkingImage, frame: Candidate) -> bool:
    """A strip end can alternate between bare backlight and opaque material."""
    w, h = frame.right-frame.left, frame.bottom-frame.top
    if not (.9*h <= w <= 1.4*h and h >= .78*image.height):
        return False
    for x in (frame.left-w//40, frame.right+w//40, frame.right-h-h//40, frame.left+h+h//40):
        if not 0 <= x < image.width:
            continue
        values = [image.px(x, frame.top+h*i//40) for i in range(2, 39)]
        if sum(v < .11 for v in values) >= 8 and sum(v > .8 for v in values) >= 6:
            return True
    return False


def square_perforations(image, frame):
    """Measure the inner tips of two rows of holes on a square exposure."""
    w, h = frame.right-frame.left, frame.bottom-frame.top
    if w < 180 or abs(w-h)*100 > h*4:
        return None, None
    reserve = max(4, math.ceil(w/135))
    sample = rotated_sampler(image, frame.angle_degrees)

    def bright_runs(bottom, d):
        y = image.height-1-d if bottom else d
        runs = []
        pos = None
        for x in range(frame.left, frame.right+1):
            if x < frame.right and sample(x, y) >= .95:
                if pos is None:
                    pos = x
            elif pos is not None:
                runs.append((pos, x-pos))
                pos = None
        return runs

    def depth(bottom):
        start = image.height-frame.bottom if bottom else frame.top
        valid = last = 0
        tips = []
        pitch = w/12

        for d in range(max(0, start-w//30), min(image.height, start+w//13)):
            runs = bright_runs(bottom, d)
            spaced = sum(abs((b-a)/pitch-1.) < .13 and .2 <= size/pitch < .7
                         for (a, size), (b, _) in zip(runs, runs[1:]))
            if spaced >= 8:
                valid += 1
                tips = runs
            elif tips:
                tips = [(x, n) for x, n in runs if max(2, w//160) <= n <= w//16
                        and any(x < p+m and p < x+n for p, m in tips)]
            if tips:
                last = d
        if valid < 3 or last+8 >= image.height:
            return None

        def falloff(x):
            def at(d):
                return sample(x, image.height-1-last-d if bottom else last+d)
            a, b = at(2), at(7)
            return a > .50 and .085 < a-b < .27 and abs(at(8)-b) < .045

        # A soft halo has a moderate falloff across the entire hole.
        radius = w//40
        for x, n in bright_runs(bottom, max(0, last-2)):
            p = x+n//2
            if not (w//80 <= n <= w//16 and frame.left+radius <= p < frame.right-radius):
                continue
            support = sum(falloff(q) for q in range(p-radius, p+radius+1))
            if 4*support >= 3*(2*radius+1):
                return last+reserve+4
        return last+reserve
    bounds = [depth(False), depth(True)]
    if bounds.count(None) == 1:
        # A clipped row of tips must match the opposite holes in phase.
        bottom = bounds[1] is None
        start = image.height-frame.bottom if bottom else frame.top
        other = bounds[not bottom]
        if start <= w//40 and other >= w//30:
            pitch = w/12
            opposite = [p+m//2 for p, m in bright_runs(not bottom, max(0, other-reserve-w//48))
                        if .20 <= m/pitch < .70]
            tips = [x+n//2 for x, n in bright_runs(bottom, 0) if .12 <= n/pitch < .65]
            if sum(any(abs(a-b) < .13*pitch for a in tips) for b in opposite) >= 8:
                last = 0
                for d in range(1, w//36+1):
                    if any(n >= 2 and any(abs(x+n//2-b) < .13*pitch for b in opposite)
                           for x, n in bright_runs(bottom, d)):
                        last = d
                if last < w//36:
                    bounds[bottom] = max(last, start)+reserve+2
    return tuple(bounds)


def _interior_holes(image, frame, base, bounds):
    """Reject unresolved periodic holes inside a square, including columns."""
    threshold = min(base+.02, .94)
    top = bounds[0] or frame.top
    bottom = image.height-bounds[1] if bounds[1] else frame.bottom
    for vertical in (False, True):
        first, end, size = ((frame.left, frame.right, image.width) if vertical
                            else (top, bottom, image.height))
        width = image.width
        last = None
        for i in range(first, end, 2):
            if .35 < i/size < .65:
                continue
            row = (image.luma[top*width+i:bottom*width+i:width] if vertical
                   else image.luma[i*width+frame.left:i*width+frame.right])
            if max(row, default=0) < threshold:
                continue
            runs, start = [], None
            for x, v in enumerate(row + [0.]):
                if v >= threshold:
                    if start is None:
                        start = x
                elif start is not None:
                    if x-start >= 3:
                        runs.append((start, x-start))
                    start = None
            if len(runs) < 5:
                continue
            spaces = [b[0]-a[0] for a, b in zip(runs, runs[1:])]
            pitch = median(spaces)
            if (max(12, .03*len(row)) <= pitch <= len(row)/4
                    and .25 <= median(n for _, n in runs)/pitch <= .8
                    and all(abs(d/pitch-1) <= .18 for d in spaces)):
                if last == i-2:
                    return True
                last = i
    return False


def _unmasked_edge(image, bottom, left, right, base, slope):
    """Verify a band of clear film on the side without a black holder."""
    w, h = image.width, image.height
    clear = [0]*4
    steps = []
    for i in range(3, 67):
        x = left+i*(right-left)//69

        def at(d):
            return image.px(x, h-1-d if bottom else d)

        outside = at(0)
        if abs(outside-base) > .034:
            continue
        clear[(i-3)//16] += 1
        for d in range(1, h//32+1):
            if at(d) < outside-.014 and at(d+1) < outside-.014:
                delta = slope*(x-w/2)
                steps.append(d + (-delta if bottom else delta))
                break
    # Each quarter must show clear film, including the two corners.
    if min(clear) < 12 or len(steps) < 18:
        return None
    depth = median(steps)
    aligned = [v for v in steps if abs(v-depth) <= 2.5]
    if len(aligned) < 18:
        return None
    return percentile(aligned, .9), slope if bottom else -slope, len(aligned)/64


def _bright_at_both_ends(image):
    """Select a perforated-strip search. Both rows still need a pitch check."""
    w, h = image.width, image.height
    return all(any(sum(image.px(w*(i+4)//72, h-1-d if bottom else d) >= .95
                       for i in range(64)) >= 10 for d in range(0, h//12, 2))
               for bottom in (False, True))


def strip_square(image: WorkingImage, limit: float) -> Optional[DetectionEvaluation]:
    w, h = image.width, image.height
    if h < 180 or not 1.2*h <= w <= 1.9*h:
        return None
    open_strip = not any(sum(image.px(x, h*i//32) < .2 for i in range(4, 29)) >= 20
                         for x in (1, w-2))
    top = _rail(image, False, open_strip)
    bottom = _rail(image, True, open_strip)
    missing = not top or not bottom
    bottom_missing = bottom is None
    top = top or (0., 0., 0.)
    bottom = bottom or (0., 0., 0.)
    no_holder = max(top[0], bottom[0]) <= 2
    punched = (missing or no_holder) and _bright_at_both_ends(image)
    if not punched and (no_holder or (open_strip and missing)):
        return None
    if abs(top[1] + bottom[1]) > .03:
        return None
    height = h - top[0] - bottom[0]
    thin = min(top[0], bottom[0]) <= 2

    pairs = []
    rail = (bottom[1] - top[1])/2
    lefts, rights = _gaps(image, False, rail, punched), _gaps(image, True, rail, punched)
    if rights and (not lefts or lefts[0][2] < rights[0][2] - .05):
        lefts.extend(_narrow_gap(image, rights[0], height, rail, 1))
    if lefts and (not rights or rights[0][2] < lefts[0][2] - .05):
        rights.extend(_narrow_gap(image, lefts[0], height, rail, -1))
    for sl, left, a in lefts:
        for sr, right, b in rights:
            error = abs((right-left)/height - 1.)
            near_end = any(p < w//20 or p >= w*36//100 for p in (left, w-right))
            if near_end and ((missing and not punched) or min(sl, sr) < .65 or error > .022):
                continue
            if open_strip and (min(sl, sr) < .48 or error > .022):
                continue
            strength = (sl+sr)/2 - 5*error
            if error < (.022 if thin else .036) and abs(a-b) < .05 and strength > .18:
                pairs.append((strength, left, right, sl, sr, (a+b)/2))
    if (not pairs and not open_strip and not thin and h >= 360
            and min(top[2], bottom[2]) >= .85 and abs(top[1]+bottom[1]) < .02):
        pairs = (_faded_pair(image, rail, height) or _shaded_pair(image, rail, height, middle=False)
                 or _shaded_pair(image, rail, height, middle=True))
    pairs.sort(reverse=True)
    if not pairs or (len(pairs) > 1 and pairs[0][0] - pairs[1][0] < .08):
        return None
    score, l, r, sl, sr, base = pairs[0]
    fits = [s for s in (_gap_slope(image, l, 1), _gap_slope(image, r, -1)) if s is not None]
    slopes = [slope for slope, _ in fits]
    slope = rail
    if len(slopes) == 1:
        slope = (slope + 2*slopes[0])/3
    elif len(slopes) == 2:
        if abs(slopes[0]-slopes[1]) <= .012:
            slope = sum(slopes)/2
        elif fits[0][1] != fits[1][1]:
            slope = next(v for v, clean in fits if clean)
        else:
            slope = median(slopes + [slope])
    if not open_strip and not thin:
        gap = square_detail(image, l, r)
        if gap and abs(gap[1]-slope) <= .01:
            slope = gap[1]
    angle = round(math.degrees(math.atan(slope)), 2)
    if abs(angle) > min(abs(limit)+.1, 2.5):
        return None
    angle = clamp(angle, -abs(limit), abs(limit))
    slope = math.tan(math.radians(angle))
    # A wider, brighter pair of film gaps can disprove a pair of scene
    # lines inside an otherwise ordinary 35mm frame.
    verified = not any(
        x + w//20 < l and s >= .6 and a > base+.03 and
        y > r+w//20 and t >= .6 and b > base+.03 and
        abs(a-b) < .05 and 1.35 <= (y-x)/height <= 1.55
        for s, x, a in lefts for t, y, b in rights
    )
    if missing and not punched:
        edge = _unmasked_edge(image, bottom_missing, l, r, base, slope)
        if not edge:
            verified = False
        elif bottom_missing:
            bottom = edge
        else:
            top = edge

    def depth(rail, turn):
        return max(1, math.ceil(rail[0] + max((rail[1]+turn)*(x-w/2) for x in (l, r))))

    top_y = depth(top, slope)
    bottom_y = h - depth(bottom, -slope)
    bounds = (l, top_y, r, bottom_y)
    texture = texture_score(image, *bounds)
    if texture < .05:
        return None
    preset = FORMAT_PRESETS["6x6"]
    aspect = aspect_score(r-l, bottom_y-top_y, preset)
    area = area_score((r-l)*(bottom_y-top_y)/(w*h), preset)
    center = max(0., 1. - math.hypot((l+r-w)/w, (top_y+bottom_y-h)/h)/.85)
    support = (sl+sr+top[2]+bottom[2])/4
    confidence = .35*aspect + .30*support + .2*score + .15*center
    candidate = Candidate(*bounds, angle, confidence, (sl+sr)/2,
                          aspect, center, area, texture, symmetry_score(*bounds, w, h),
                          inside_outside_score(image, *bounds), support, min(sl, sr))
    bounds = square_perforations(image, candidate)
    sides = sum(d is not None for d in bounds)
    if sides == 1 or (punched and sides != 2):
        return None
    candidate.boundary_valid = verified and not _interior_holes(image, candidate, base, bounds)
    return DetectionEvaluation(candidate, len(pairs), [candidate], 1)
