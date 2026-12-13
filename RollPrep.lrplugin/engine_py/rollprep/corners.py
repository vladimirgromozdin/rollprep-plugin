"""Recognize sharp, repeated gate rounding without trimming soft vignetting."""
from .scoring import rotated_sampler


def rounded_corner_inset(candidate, image):
    sample = rotated_sampler(image, candidate.angle_degrees)
    limit = max(4, int(min(candidate.right-candidate.left, candidate.bottom-candidate.top)*.03))
    insets = [2, 2, 2, 2]
    supported = 0
    for corner, (x, y, dx, dy) in enumerate((
        (candidate.left, candidate.top, 1, 1),
        (candidate.right, candidate.top, -1, 1),
        (candidate.right, candidate.bottom, -1, -1),
        (candidate.left, candidate.bottom, 1, -1),
    )):
        def value(d):
            return sum(sample(max(0, x+dx*(d+k)), max(0, y+dy*(d-k))) for k in (-1, 0, 1))/3
        outside = (value(-4)+value(-3))/2
        if abs((value(0)+value(1))/2-outside) >= .03:
            continue  # The corner has already crossed into the photograph.
        trace = [value(d) for d in range(-1, limit+2)]
        strength, depth = max((abs(trace[d]-trace[d+2]), d) for d in range(2, limit))
        if depth >= 3 and strength >= .05 and strength >= .5*(max(trace)-min(trace)):
            insets[corner] = depth+1
            supported += 1
    # A single scene edge is not evidence of a rounded gate. Broad density
    # falloff also fails the sharpness test above and keeps the normal inset.
    if supported < 3:
        return (2, 2, 2, 2)
    tl, tr, br, bl = insets
    return max(tl, bl), max(tl, tr), max(tr, br), max(br, bl)
