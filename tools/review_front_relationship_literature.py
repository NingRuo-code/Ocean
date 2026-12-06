"""Archive publisher evidence used to frame the front/activity relationship study."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from html.parser import HTMLParser
import hashlib
import json
from pathlib import Path
import re

import requests

SOURCES={
 'xing2026':'https://www.nature.com/articles/s41467-026-71250-0',
 'xing2025':'https://essd.copernicus.org/articles/17/2831/2025/',
 'nieto2017':'https://repository.library.noaa.gov/view/noaa/62817',
 'gfw':'https://globalfishingwatch.org/datasets-and-code/'
}


class Text(HTMLParser):
    def __init__(self):super().__init__();self.bits=[];self.ignore=0
    def handle_starttag(self,tag,attrs):
        if tag in ('script','style'):self.ignore+=1
        if tag in ('p','h1','h2','h3','li','div'):self.bits.append('\n')
    def handle_endtag(self,tag):
        if tag in ('script','style'):self.ignore=max(0,self.ignore-1)
        if tag in ('p','h1','h2','h3','li','div'):self.bits.append('\n')
    def handle_data(self,data):
        if not self.ignore:self.bits.append(data)


def fetch(item):
    name,url=item;out=Path('outputs/front-relations-20261205/literature');out.mkdir(parents=True,exist_ok=True)
    r=requests.get(url,timeout=(20,60));r.raise_for_status();raw=r.content;r.encoding='utf-8'
    (out/f'{name}.html').write_bytes(raw);parser=Text();parser.feed(r.text)
    paragraphs=[re.sub(r'\s+',' ',s).strip() for s in ''.join(parser.bits).split('\n')]
    paragraphs=[s for s in paragraphs if s];(out/f'{name}.txt').write_text('\n\n'.join(paragraphs),encoding='utf8')
    relevant=[s for s in paragraphs if len(s)>80 and re.search('cold|warm|distance|fishing effort|CPUE|barrier|intensit',s,re.I)]
    meta={'url':url,'final_url':r.url,'status':r.status_code,'retrieved_utc':datetime.now(timezone.utc).isoformat(),'sha256':hashlib.sha256(raw).hexdigest(),'excerpts':relevant}
    (out/f'{name}-evidence.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf8')
    return name,len(raw),len(relevant)


if __name__=='__main__':
    with ThreadPoolExecutor(max_workers=4) as pool:
        for result in pool.map(fetch,SOURCES.items()):print(*result,flush=True)
