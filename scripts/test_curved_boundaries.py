#!/usr/bin/env python3
"""Bowed film edges need an inscribed rectangle, not a straight-line rejection."""
import json
import subprocess
import tempfile
from pathlib import Path
from dataclasses import replace

from test_tight_crops import ROOT, frame_image
from test_engine_py import write_bmp
from rollprep.detection import detect_candidate_evaluation
from rollprep.profiles import format_preset
from rollprep.refinement import crop_from_candidate_with_diagnostics


def main():
    image, (l,t,r,b) = frame_image(1.5, margin=40, long_side=900)
    sag = 12
    values = list(image.luma)
    for y in range(image.height):
        for x in range(l,r):
            curve = sag * 4*(x-l)*(r-x)/(r-l)**2
            if y < t+curve or y >= b-curve:
                values[y*image.width+x] = .88
    image = replace(image, luma=values)
    settings = {'format':'35mm','target':'inside_image','insetMode':'auto','aspectLock':False,
                'maskSafety':'nlp_safe','minConfidence':.65,'maxRotationDegrees':0,'stabilizeRoll':False}
    def check(crop):
        bounds = [crop[k]*n for k,n in zip(('left','top','right','bottom'),(image.width,image.height)*2)]
        assert bounds[1] >= t+sag and bounds[3] <= b-sag, ('bow retained', bounds)
        area = (bounds[2]-bounds[0])*(bounds[3]-bounds[1])
        assert area >= (r-l)*(b-t-2*sag)*.97, ('excess inset', bounds)
    e = detect_candidate_evaluation(image, 0, format_preset(settings))
    assert e and e.best.boundary_valid and e.best.confidence >= .65, e.best if e else None
    check(crop_from_candidate_with_diagnostics(e.best,image,settings)[0])
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp); path = tmp/'bowed.bmp'
        write_bmp(path,image.width,image.height,[[(round(image.px(x,y)*255),)*3 for x in range(image.width)] for y in range(image.height)])
        manifest = tmp/'manifest.json'
        manifest.write_text(json.dumps({'version':1,'settings':settings,'photos':[{'id':'bowed','path':str(path)}]}))
        result, = json.loads(subprocess.check_output([str(ROOT/'engine/target/release/rollprep-engine'),str(manifest)]))['results']
        assert result['status'] == 'ok', result
        check(result['crop'])
    print('Bowed film boundary safety passed in Python and Rust')


if __name__ == '__main__':
    main()
