"""Robust fits to the four exposed-frame edges, independent of scene geometry."""
import math
from dataclasses import replace
from .geometry import rotated_view, border_luma_median
from .scoring import has_uniform_mask_ring, refined_confidence, rotated_sampler, frame_boundary_support


def inner_rebate_edges(candidate, image):
    """Find a second exposed edge only behind a smooth strip of film base."""
    sample = rotated_sampler(image, candidate.angle_degrees)
    bounds, polarities = {}, {}
    rim_support = set()
    for edge in ('left', 'right', 'top', 'bottom'):
        vertical = edge in ('left', 'right')
        direction = 1 if edge in ('left', 'top') else -1
        start, end = (candidate.top, candidate.bottom) if vertical else (candidate.left, candidate.right)
        depth = candidate.right-candidate.left if vertical else candidate.bottom-candidate.top
        old = getattr(candidate, edge)
        qs = range(start+(end-start)//10, end-(end-start)//10, max(1,(end-start)//80))
        strips = {}
        def values(offset):
            if offset not in strips:
                p = old+direction*offset
                strips[offset] = [sample(p,q) if vertical else sample(q,p) for q in qs]
            return strips[offset]
        outside_rim, inside_rim = values(-3), values(3)
        if outside_rim and sum(outside_rim)/len(outside_rim) < .45 and sum(b-a for a,b in zip(outside_rim,inside_rim))/len(outside_rim) > .08:
            rim_support.add(edge)
        best = None
        n = len(qs)
        if not n:
            continue
        mid = (n-1)/2
        denom = max(1, sum((i-mid)**2 for i in range(n)))
        for offset in range(4, max(5, int(depth*.08))):
            outside, inside = values(offset-3), values(offset+3)
            om, im = sum(outside)/n, sum(inside)/n
            previous = values(max(0,offset-5))
            if abs(om-sum(previous)/n) >= .04:
                continue
            polarity = -1 if offset <= max(6,depth*.02) and om < .45 and im-om > .08 else 1
            delta = sum(max(-.04,min(.04,polarity*(a-b))) for a,b in zip(outside,inside))/n
            if delta <= .012 or (best and (polarity,delta) <= (best[2],best[0])):
                continue
            fraction = sum(polarity*(a-b) > .005 for a,b in zip(outside,inside))/n
            if fraction <= .45:
                continue
            # Uneven backlights produce a smooth brightness ramp along rebate.
            # Remove that ramp before deciding whether the strip is textured.
            slope = sum((i-mid)*(v-om) for i,v in enumerate(outside))/denom
            os = math.sqrt(sum((v-om-slope*(i-mid))**2 for i,v in enumerate(outside))/n)
            ins = math.sqrt(sum((v-im)**2 for v in inside)/n)
            # Dark mount/holder rims and unevenly lit clear strips are rebate when every sample agrees.
            flat = (os < max(.025,ins*.50)
                    or (polarity < 0 and om < .25 and fraction >= .90 and delta >= .03)
                    or (os < .06 and fraction >= .98 and delta >= .035))
            if (fraction > .65 or (polarity > 0 and os < .012)) and flat:
                best = (delta,offset,polarity)
        if best is not None:
            bounds[edge] = old+direction*best[1]
            polarities[edge] = best[2]
    # A single dark line can be scene detail. A narrow mounting rim must
    # establish itself on multiple sides before we remove it.
    # A dark holder outside a newly found bright rebate does not corroborate
    # an inner dark rim on another side; it may just border dark scene detail.
    rim_support = {edge for edge in rim_support if polarities.get(edge,0) <= 0}
    new_rims = {edge for edge,p in polarities.items() if p < 0}
    if len(new_rims) < 2 and len(rim_support | new_rims) < 4:
        for edge in list(polarities):
            if polarities[edge] < 0:
                del bounds[edge]
                del polarities[edge]
    return replace(candidate, **bounds), polarities


def fit_edges(candidate, image, rebate_edges=()):
    fits = []
    for edge in ('left', 'right', 'top', 'bottom'):
        vertical = edge in ('left', 'right')
        direction = 1 if edge in ('left', 'top') else -1
        start, end = (candidate.top, candidate.bottom) if vertical else (candidate.left, candidate.right)
        old = getattr(candidate, edge)
        limit = image.width if vertical else image.height
        radius = 5 if edge in rebate_edges else max(5, int(limit * .015))
        trim = max(2, int((end-start) * .04))
        band = min(4, old, limit-1-old)
        def contrast(q):
            a, b = old-direction*band, old+direction*band
            return image.px(a,q)-image.px(b,q) if vertical else image.px(q,a)-image.px(q,b)
        polarity = rebate_edges[edge] if edge in rebate_edges else (1 if sum(contrast(q) for q in range(start+trim,end-trim,max(1,(end-start)//80))) >= 0 else -1)
        points = []
        samples = range(start+trim, end-trim, max(1, (end-start)//80))
        positions = range(max(2,old-radius), min(limit-3,old+radius)+1)
        sign = polarity * direction
        px = image.px
        for q in samples:
            if not positions:
                continue
            # Adjacent differences share a sample. On ties keep the closest
            # position to the seed, then the first in scan order.
            first = positions.start - 1
            previous = px(first, q) if vertical else px(q, first)
            strongest, position = 0., old
            for p in positions:
                current = px(p, q) if vertical else px(q, p)
                strength = sign * (previous-current)
                if strength > strongest or (strength == strongest and abs(p-old) < abs(position-old)):
                    strongest, position = strength, p
                previous = current
            if strongest >= .003:
                points.append((q,float(position)))
        # A few strong pixels cannot establish a frame side.
        if len(points) < 12:
            fits.append(None)
            continue
        anchors = points[::max(1,len(points)//12)]
        lines = [((b[1]-a[1])/(b[0]-a[0]), a) for i,a in enumerate(anchors) for b in anchors[i+1:]
                 if b[0]-a[0] > (end-start)*.35]
        if not lines:
            fits.append(None)
            continue
        def inliers(line):
            slope, (q0,p0) = line
            return [(q,p) for q,p in points if abs(p-p0-slope*(q-q0)) <= 1.5]
        line = max(lines, key=lambda line: (len(inliers(line)), -abs(line[0])))
        good = inliers(line)
        # Film curl is smooth. Only accept a quadratic when a continuous set
        # of measured edge pixels supports it better than the straight fit.
        curve = None
        if len(good) < len(samples)*.85:
            for i,a in enumerate(anchors):
                for j,b in enumerate(anchors[i+1:],i+1):
                    for c in anchors[j+1:]:
                        if min(b[0]-a[0],c[0]-b[0]) < (end-start)*.2:
                            continue
                        slope = (b[1]-a[1])/(b[0]-a[0])
                        bend = ((c[1]-b[1])/(c[0]-b[0])-slope)/(c[0]-a[0])
                        if abs(bend)*(end-start)**2/4 > limit*.025:
                            continue
                        def value(q):
                            return a[1]+(q-a[0])*(slope+(q-b[0])*bend)
                        curved_good = [(q,p) for q,p in points if abs(p-value(q)) <= 1.5]
                        if len(curved_good) >= len(samples)*.75 and len(curved_good) > len(good)+6:
                            curve = (a,b,slope,bend)
                            good = curved_good
        def fitted_position(q):
            if curve is None:
                return line[1][1]+line[0]*(q-line[1][0])
            a,b,slope,bend = curve
            return a[1]+(q-a[0])*(slope+(q-b[0])*bend)
        # Texture may win the local maximum even where the fitted edge is
        # visible. Check evidence on the line itself before rejecting it.
        supported = 0
        for q in samples:
            p = round(fitted_position(q))
            supported += max((polarity*direction*((image.px(z-1,q)-image.px(z,q)) if vertical
                             else (image.px(q,z-1)-image.px(q,z)))
                             for z in range(max(1,p-1),min(limit-1,p+1)+1)), default=0) >= .003
        outside = []
        for q,p in good:
            z = max(0,min(limit-1,round(p)-direction*4))
            outside.append(image.px(z,q) if vertical else image.px(q,z))
        om = sum(outside)/max(1,len(outside))
        outside_flat = sum((v-om)**2 for v in outside)/max(1,len(outside)) < .02**2
        weak_rebate = polarity > 0 and outside_flat
        if len(good) < 12 or len(good) < len(samples)*.25 or (len(good) < len(samples)*.50 and not weak_rebate) or supported < len(samples)*.65 or good[-1][0]-good[0][0] < (end-start)*.75:
            fits.append(None)
            continue
        mq = sum(q for q,p in good)/len(good); mp = sum(p for q,p in good)/len(good)
        slope = sum((q-mq)*(p-mp) for q,p in good)/max(1e-9,sum((q-mq)**2 for q,p in good))
        intercept = mp-slope*mq
        a, b = intercept+slope*start, intercept+slope*end
        if curve is not None:
            a,b = fitted_position(start),fitted_position(end)
            slope = (b-a)/(end-start)
            # Move the chord inside the entire arc, including its middle.
            inset = direction*max(0,-direction*curve[3]*(end-start)**2/4)
            a,b = a+inset,b+inset
        points = ((a,start),(b,end)) if vertical else ((start,a),(end,b))
        fits.append((math.degrees(math.atan(slope)) * (1 if vertical else -1), points))
    return fits


def contains_backlit_mount(c, image):
    """A light-table edge can enclose a bright strip and the slide's black rim."""
    sample = rotated_sampler(image, c.angle_degrees)
    w, h = c.right - c.left, c.bottom - c.top
    for vertical, edge, sign, start, span, depth in (
        (True, c.left, 1, c.top, h, w), (True, c.right, -1, c.top, h, w),
        (False, c.top, 1, c.left, w, h), (False, c.bottom, -1, c.left, w, h),
    ):
        across = range(start + span//10, start + span - span//10, max(1, span//40))
        def pixel(d, q):
            p = edge + sign*d
            return sample(p, q) if vertical else sample(q, p)
        count = len(across)
        if depth < 40 or count < 12 or sum(pixel(depth//25, q) > .75 for q in across)*10 < count*9:
            continue
        gap = max(depth//50, 2)
        for d in range(depth//20, depth//7):
            rim = recovery = 0
            for q in across:
                v = pixel(d, q)
                if v < .13 and pixel(d-gap, q) > .75:
                    rim += 1
                    if pixel(d+gap, q) > v + .07:
                        recovery += 1
            if rim*10 >= count*9 and recovery*2 >= count:
                return True
    return False


def refine_frame(candidate, image, max_rotation, cache=None):
    """Reuse the fit across formats, but score it using each format's priors."""
    key = candidate.left, candidate.top, candidate.right, candidate.bottom, candidate.angle_degrees
    if cache is None:
        cache = {}
    if key not in cache:
        cache[key] = _fit_geometry(candidate, image, max_rotation)
    geometry, rescore, valid = cache[key]
    fitted = replace(candidate, **geometry)
    confidence = refined_confidence(fitted, image) if rescore else candidate.confidence
    return replace(fitted, confidence=confidence if valid else min(confidence, .59), boundary_valid=valid)


def _fit_geometry(candidate, image, max_rotation, search_rebate=True, rebate_edges=()):
    seed_support = frame_boundary_support(image,candidate.left,candidate.top,candidate.right,candidate.bottom,candidate.angle_degrees)
    rotated = rotated_view(image,candidate.angle_degrees,border_luma_median(image))
    fits = fit_edges(candidate,rotated,rebate_edges)
    angles = [fit[0] for fit in fits if fit is not None]
    correction = 0.0
    if len(angles) >= 2 and max_rotation >= .125:
        correction = (min(angles)+max(angles))/2
        angle = max(-abs(max_rotation),min(abs(max_rotation),candidate.angle_degrees+correction))
        angle = round(angle,2)
        correction = angle-candidate.angle_degrees
        candidate = replace(candidate,angle_degrees=angle)
    co, si = math.cos(math.radians(correction)), math.sin(math.radians(correction))
    cx, cy = (image.width-1)/2, (image.height-1)/2
    bounds = {}
    for edge,fit in zip(('left','right','top','bottom'),fits):
        if fit is not None:
            points = [(co*(x-cx)-si*(y-cy)+cx, si*(x-cx)+co*(y-cy)+cy) for x,y in fit[1]]
            coordinates = [p[0 if edge in ('left','right') else 1] for p in points]
            bounds[edge] = math.ceil(max(coordinates)) if edge in ('left','top') else math.floor(min(coordinates))
    if not search_rebate:
        # A second fit may refine an inner boundary but must not move any side
        # back outside the rectangle established in the first fit, beyond the
        # few pixels a corrected rotation can legitimately shift a fitted edge.
        for edge, points in (
            ('left',((candidate.left,candidate.top),(candidate.left,candidate.bottom))),
            ('right',((candidate.right,candidate.top),(candidate.right,candidate.bottom))),
            ('top',((candidate.left,candidate.top),(candidate.right,candidate.top))),
            ('bottom',((candidate.left,candidate.bottom),(candidate.right,candidate.bottom))),
        ):
            values = [(co*(x-cx)-si*(y-cy)+cx) if edge in ('left','right') else
                      (si*(x-cx)+co*(y-cy)+cy) for x,y in points]
            if edge in ('left','top'):
                bounds[edge] = max(bounds.get(edge,getattr(candidate,edge)),math.ceil(max(values))-4)
            else:
                bounds[edge] = min(bounds.get(edge,getattr(candidate,edge)),math.floor(min(values))+4)
    candidate = replace(candidate,**bounds)
    angle = math.radians(candidate.angle_degrees)
    corners_inside = True
    for x in (candidate.left,candidate.right):
        for y in (candidate.top,candidate.bottom):
            dx,dy = x-(image.width-1)/2,y-(image.height-1)/2
            sx = math.cos(angle)*dx+math.sin(angle)*dy+(image.width-1)/2
            sy = -math.sin(angle)*dx+math.cos(angle)*dy+(image.height-1)/2
            corners_inside &= 0 <= sx < image.width and 0 <= sy < image.height
    valid = corners_inside and candidate.left+4 < candidate.right and candidate.top+4 < candidate.bottom
    valid &= all(fit is not None and abs(fit[0]-correction) <= 1.0 for fit in fits)
    if corners_inside and candidate.left+4 < candidate.right and candidate.top+4 < candidate.bottom and search_rebate and (valid or min(seed_support) >= .5):
        inner, edges = inner_rebate_edges(candidate, image)
        if inner != candidate:
            return _fit_geometry(inner, image, max_rotation, search_rebate=False, rebate_edges=edges)
    rescore = valid
    if valid and has_uniform_mask_ring(image, candidate.left, candidate.top, candidate.right, candidate.bottom, candidate.angle_degrees):
        valid = False
    if valid and contains_backlit_mount(candidate, image):
        valid = False
    if valid:
        # Resampling after straightening must still find the same four sides.
        # Large drift signals a competing holder/scene edge, not precision.
        check_image = rotated_view(image,candidate.angle_degrees,border_luma_median(image))
        support = frame_boundary_support(image,candidate.left,candidate.top,candidate.right,candidate.bottom,candidate.angle_degrees)
        missing = 0
        for index,(edge,fit) in enumerate(zip(('left','right','top','bottom'),fit_edges(candidate,check_image,rebate_edges))):
            if fit is None:
                missing += 1
                if missing > 1 or support[index] < .5:
                    valid = False
                    break
                continue
            positions = [p[0 if edge in ('left','right') else 1] for p in fit[1]]
            fitted = max(positions) if edge in ('left','top') else min(positions)
            if abs(fit[0]) > 1.0 or abs(fitted-getattr(candidate,edge)) > 4:
                valid = False
                break
    geometry = {key: getattr(candidate, key) for key in ("left", "top", "right", "bottom", "angle_degrees")}
    return geometry, rescore, valid
