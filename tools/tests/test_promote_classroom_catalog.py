"""Isolated D1 contract. Only source providers and study constants are replaced by a two-cell fixture."""

import base64
import csv
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile, ZipInfo

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import promote_classroom_catalog as gate

DAY = "2024-09-02"
PROJECT = Path(__file__).resolve().parents[2]


def write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gate.canonical(obj))


@pytest.fixture
def sample(tmp_path, monkeypatch):
    intake, atlas = tmp_path/"intake", tmp_path/"atlas"
    folder = atlas/DAY
    folder.mkdir(parents=True)
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "OUT", atlas)
    monkeypatch.setattr(gate, "INTAKE", intake)
    raw = {}
    for k, name in gate.locations(DAY).items():
        path = tmp_path/"data/raw"/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(k.encode())
        raw[k] = gate.sha_file(path)
    monkeypatch.setattr(gate,"inputs",lambda:{DAY:{k:dict(status="verified",sha256=v) for k,v in raw.items()}})
    mask = b"\1\1"+bytes(108*128-2)
    monkeypatch.setattr(gate,"MASK_SHA",gate.digest(mask))
    prediction = gate.canonical({"cells":[0],"model":[7.5],"prob":[0.9]})
    weights = gate.digest(b"synthetic weights")
    write(tmp_path/"docs/reports/monthly-selection/model.json",{"model":"synthetic","weight_sha256":weights})
    b6 = dict(date=DAY,bit_identical_with_sealed_field=True,sealed_field_sha256=gate.digest(prediction),
              observed_source_sha256=raw["gfw"],eligible_cells=1,weight_sha256=weights)
    field = intake/"forecast-audit"/(DAY+".json")
    write(field,b6)
    register = {"per_day_sha256":{DAY:gate.sha_file(field)}}
    write(intake/"forecast-audit/receipt.json",register)
    rows = [dict(cell=i,lon=118.125+i/4,lat=18.125,noaa_water_pixels=25,valid_sst_pixels=25,
                 original_front_missing_water_pixels=0,original_front_line_water_pixels=i,
                 observed_hours=hours,display_estimated_hours="",estimate_method="",
                 forecast_status="rule_ineligible" if i else "eligible") for i,hours in enumerate((0,3))]
    with (folder/"cells.csv").open("w",encoding="utf8",newline="") as stream:
        writer = csv.DictWriter(stream, rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    summary = dict(date=DAY,domain=list(gate.BOUNDS),raw_hashes=raw,output_cells_sha256=gate.sha_file(folder/"cells.csv"),
                   four_layers_accepted=True,forecast_audit_sha256=gate.sha_file(field),
                   unresolved_grids={k:0 for k in gate.GAPS},four_neighbour_gap_clusters={
                       k:{"component_count":0,"largest":[]} for k in gate.GAPS})
    write(folder/"summary.json",summary)
    origin=tmp_path/"original-reference"
    shutil.copytree(folder,origin)
    def replay(source,target,registry):
        assert source == intake/DAY and registry == register
        for item in origin.iterdir():
            shutil.copyfile(item,target/item.name)
    monkeypatch.setattr(gate,"replay_atlas",replay)
    keys = {"effort":gate.canonical({"date":DAY,"source_sha256":raw["gfw"],"cells":[
        {"lon":r["lon"],"lat":r["lat"],"hours":r["observed_hours"]} for r in rows]}),
        "front":b"synthetic-front","sst":b"synthetic-sst","prediction":prediction}
    original={}
    def candidate(label):
        products={k:{"file":k,"sha256":gate.digest(v)} for k,v in keys.items()}
        history=gate.canonical(dict(date="2024-08-31",source={"unit":"fishing_hours"},bbox=[118,18,150,45],
                                    spatial_resolution_deg=0.25,cells=[]))
        catalog=dict(schema="ocean-classroom-dates/v1",stage="private-qa",default_day=DAY,
                     days={DAY:dict(forecast="september",products=products,history_sha256={"2024-08-31":gate.digest(history)})})
        assets={**keys,gate.WEB+"data/effort/2024-08-31.json":history,
                gate.WEB+"data/effort/2024-08-30.json":b"{}",
                gate.CATALOG_FILE:b"window.OceanClassroomDates="+gate.canonical(catalog)+b";",
                gate.WEB+"data/regional/index.js":b"window.OceanRegionalArchive="+gate.canonical({
                    "shape":[108,128],"ocean":base64.b64encode(mask).decode()})+b";",
                "viewer.html":label.encode()}
        assets["release.json"]=gate.canonical({"base_commit":"synthetic-fixture","desktop_demo":{"catalog":catalog},
                                               "files":{k:gate.digest(v) for k,v in assets.items()}})
        path=tmp_path/(label+".zip")
        with ZipFile(path,"x") as archive:
            for name,data in assets.items():
                archive.writestr(ZipInfo(name),data)
        original["bytes"]=path.read_bytes()
        return path
    monkeypatch.setattr(gate,"rebuild_display",lambda days,target: target.mkdir())
    def rebuild(base,layers,output,request,seal):
        assert list(json.loads(request.read_bytes())["days"])==[DAY]
        output.write_bytes(original["bytes"])
        return gate.sha_file(output)
    monkeypatch.setattr(gate,"build",rebuild)
    return candidate, folder, rows


def test_valid_local_promotion_retry_rollback_and_restoration(tmp_path,sample):
    make,_,_ = sample
    store=tmp_path/"verified"
    v1=gate.select(store,make("one"))
    assert gate.select(store,tmp_path/"one.zip")==v1
    v2=gate.select(store,make("two"))
    assert v2!=v1
    assert gate.select(store)==v1
    assert gate.select(store)==v2
    assert len(list(store.glob("*.zip")))==2
    with ZipFile(store/(v2["archive_sha256"]+".zip")) as z:
        data=json.loads(z.read("release.json"))
        assert data["desktop_demo"]["catalog"]["stage"]=="verified"
        assert data["desktop_demo"]["acceptance"]["days"][DAY]["sea_cells"]==2


@pytest.mark.parametrize("error", ["summary-bit","cells","source","row","asset","empty-cluster","domain"])
def test_invalid_candidate_keeps_previous_version(tmp_path,sample,error):
    make,folder,_=sample
    store=tmp_path/"verified"
    gate.select(store,make("one"))
    pointer=(store/"verified.json").read_bytes()
    second=make("two")
    summary=json.loads((folder/"summary.json").read_bytes())
    if error=="summary-bit":
        summary["unresolved_grids"]["effort"]=1
    elif error=="domain":
        summary["domain"]=[120,25,122,30]
    elif error=="cells":
        (folder/"cells.csv").write_text("missing",encoding="utf8")
    elif error=="source":
        (tmp_path/"data/raw"/gate.locations(DAY)["gfw"]).write_bytes(b"changed")
    elif error=="row":
        summary["counts"]={"sea_cells":2}
    elif error=="asset":
        with ZipFile(second,"a") as z:
            z.writestr("unlisted.txt","extra")
    elif error=="empty-cluster":
        summary["four_neighbour_gap_clusters"]["sst"]["component_count"]=1
    write(folder/"summary.json",summary)
    with pytest.raises(ValueError):
        gate.select(store,second)
    assert (store/"verified.json").read_bytes()==pointer
    assert len(list(store.glob("*.zip")))==1


@pytest.mark.parametrize(("key","value"),[("observed_hours",""),("observed_hours","nan"),
    ("display_estimated_hours","4"),("forecast_status","rule_ineligible"),("valid_sst_pixels",24),
    ("original_front_missing_water_pixels",1),("noaa_water_pixels",0),("cell",1),("lon",119)])
def test_missing_grid_or_misrepresented_values_rejected(sample,key,value):
    _,_,rows=sample
    rows[0][key]=value
    with pytest.raises(ValueError):
        gate.check_cells(rows,{0,1},{(118.125,18.125):0,(118.375,18.125):3},{0})


def test_estimate_only_counts_with_matching_visible_method_and_value(sample):
    _,_,rows=sample
    rows[1].update(observed_hours="",display_estimated_hours="2.5",estimate_method="spatial")
    measured={(118.125,18.125):0}
    gate.check_cells(rows,{0,1},measured,{0},{1:("spatial",2.5)})
    for bad in [{}, {1:("temporal",2.5)}, {1:("spatial",2.0)}]:
        with pytest.raises(ValueError):
            gate.check_cells(rows,{0,1},measured,{0},bad)


@pytest.mark.parametrize("damage",["browser","layer","evidence","day"])
def test_readonly_startup_requires_same_accepted_browser_api_and_products(tmp_path,sample,damage):
    make,_,_=sample
    store=tmp_path/"verified"
    ref=gate.select(store,make("one"))
    with ZipFile(store/(ref["archive_sha256"]+".zip")) as z:
        manifest=json.loads(z.read("release.json"))
        browser=z.read(gate.CATALOG_FILE)
    if damage=="browser":
        browser=browser.replace(DAY.encode(),b"2024-09-01")
    elif damage=="layer":
        manifest["files"]["effort"]="0"*64
    elif damage=="evidence":
        del manifest["desktop_demo"]["acceptance"]["days"][DAY]["cells_sha256"]
    elif damage=="day":
        del manifest["desktop_demo"]["acceptance"]["days"][DAY]
    with pytest.raises((ValueError,KeyError)):
        gate.verify_classroom_catalog(manifest,browser)


def test_extracted_fixture_cold_api_and_static_calendar_in_new_process(tmp_path,sample):
    make,_,_=sample
    store=tmp_path/"verified"
    selected=gate.select(store,make("one"))
    extracted=tmp_path/"app"
    with ZipFile(store/(selected["archive_sha256"]+".zip")) as z:
        z.extractall(extracted)
    shutil.copyfile(PROJECT/"deploy/public-v2/server.py", extracted/"server.py")
    script = """
import json
from fastapi.testclient import TestClient
from server import app
with TestClient(app) as client:
    dates=client.get('/api/classroom/dates').json()
    assert dates['stage']=='verified' and list(dates['days'])==['2024-09-02']
    assert client.get('/api/classroom/dates/2024-09-01').status_code==404
    for path in ('/api/fishing/2024-09-01','/api/frontend/day/2024-09-01',
                 '/api/fishing-advice/2024-09-01','/api/viewport?date=2024-09-01&bbox=118,19,120,21&step=1'):
        assert client.get(path).status_code==404, path
    for verb in ('post','delete','put','patch'):
        assert getattr(client,verb)('/api/selection/session').status_code==405
    assert client.get('/api/selection/plans').status_code==404
    assert client.get('/api/fishing/2024-08-31').json()['date']=='2024-08-31'
    assert client.get('/api/classroom/dates/2024-08-31').status_code==404
    assert client.get('/data/effort/2024-08-31.json').status_code==200
    assert client.get('/data/effort/2024-08-30.json').status_code==404
    browser=client.get('/data/classroom-dates.js').content
    assert json.loads(browser.removeprefix(b'window.OceanClassroomDates=')[:-1])['days']==dates['days']
    print(client.get('/api/release').json()['release_id'])
"""
    proc=subprocess.run([sys.executable,"-c",script],cwd=extracted,env={**os.environ,"PYTHONPATH":str(PROJECT/"backend")},
                        capture_output=True,text=True,timeout=45)
    assert proc.returncode==0,proc.stderr
    assert proc.stdout.strip()==selected["release_id"]
