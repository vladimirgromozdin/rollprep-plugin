#!/usr/bin/env python3
"""A crop must stay inside a rounded exposed gate, including its corners."""
import json
import math
import subprocess
import tempfile
from dataclasses import replace
from pathlib import Path

from test_tight_crops import ROOT, frame_image
from test_engine_py import write_bmp
from rollprep.detection import detect_candidate_evaluation
from rollprep.profiles import format_preset
from rollprep.refinement import crop_from_candidate_with_diagnostics


def assert_rounded(crop, image, truth, radius):
    l,t,r,b=truth
    for x in (crop['left']*image.width,crop['right']*image.width):
        for y in (crop['top']*image.height,crop['bottom']*image.height):
            dx=max(l+radius-x,0,x-(r-radius))
            dy=max(t+radius-y,0,y-(b-radius))
            assert math.hypot(dx,dy)<=radius+.01, ('rounded border retained',x,y,dx,dy)
    optimal_inset=radius*(1-1/math.sqrt(2))
    reference=(r-l-2*optimal_inset)*(b-t-2*optimal_inset)
    area=(crop['right']-crop['left'])*image.width*(crop['bottom']-crop['top'])*image.height
    assert area>=reference*.97, ('excess corner inset',area/reference)


def main():
    image,truth=frame_image(1.5,margin=36,long_side=1000)
    radius=48
    l,t,r,b=truth
    pixels=list(image.luma)
    for y in range(image.height):
        for x in range(image.width):
            dx=max(l+radius-x,0,x-(r-radius-1))
            dy=max(t+radius-y,0,y-(b-radius-1))
            if math.hypot(dx,dy)>radius:
                pixels[y*image.width+x]=.88
    image=replace(image,luma=pixels)
    settings={'format':'35mm','target':'inside_image','insetMode':'auto','aspectLock':False,
              'minConfidence':.65,'maxRotationDegrees':0}
    evaluation=detect_candidate_evaluation(image,0,format_preset(settings))
    assert evaluation and evaluation.best.boundary_valid
    crop,_,_=crop_from_candidate_with_diagnostics(evaluation.best,image,settings)
    assert_rounded(crop,image,truth,radius)
    with tempfile.TemporaryDirectory() as tmp:
        tmp=Path(tmp);path=tmp/'rounded.bmp'
        write_bmp(path,image.width,image.height,[[(round(image.px(x,y)*255),)*3 for x in range(image.width)] for y in range(image.height)])
        manifest=tmp/'manifest.json';manifest.write_text(json.dumps({'version':1,'settings':settings,'photos':[{'id':'rounded','path':str(path)}]}))
        result=json.loads(subprocess.check_output([str(ROOT/'engine/target/release/rollprep-engine'),str(manifest)]))['results'][0]
        assert result['status']=='ok',result
        assert_rounded(result['crop'],image,truth,radius)
    print('Rounded-gate safety and retained-area checks passed in Python and Rust')


if __name__=='__main__':
    main()
