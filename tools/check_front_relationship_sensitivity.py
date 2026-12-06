"""Post-analysis spatial-scale and sample-thinning sensitivity, all settings retained."""
import argparse
import json
from pathlib import Path
import numpy as np
from analyze_front_relationships import fit_adjusted


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('analysis',type=Path);a=p.parse_args()
    with np.load(a.analysis/'regression-sample.npz') as f:sample={k:f[k] for k in f.files}
    result={'purpose':'post-analysis sensitivity; no selection of favorable configurations','settings':{}}
    mask=sample['day']>=91
    for name,pixels,thinning in [('position_0.5deg',10,None),('position_2deg',40,None),('half_sample_42',20,42),('half_sample_2026',20,2026)]:
        selected=mask.copy()
        if thinning is not None:selected&=np.random.default_rng(thinning).random(len(mask))<.5
        result['settings'][name]={}
        for kind in ['distance','side','strength']:
            result['settings'][name][kind]=fit_adjusted(sample,kind,selected,pixels)
            (a.analysis/'sensitivity-results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')
            print(name,kind,flush=True)
    print('sensitivity done',flush=True)


if __name__=='__main__':main()
