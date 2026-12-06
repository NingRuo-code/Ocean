"""Install the public AI candidate on Qingdao loopback, leaving the production pointer alone."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from urllib.request import urlopen
from zipfile import ZipFile, ZIP_DEFLATED


ROOT = Path(__file__).resolve().parents[1]
PARENT = "sha256:7a63f0762816fc5a199926f13804235ef22eefbf446c7f0f14b1993847f1cd1f"
WEB = "frontend/prototype/"
FILES = {"server.py","ai_chat.py","ai_evidence.py","ai_public_sources.json","release.json",
         *(WEB+f for f in ("index.html","prototype-shell.js","ocean-usability.js","analysis.css","analysis.js"))}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def remote(delta, version, port):
    releases = Path("/opt/ocean-campus/releases")
    parent = Path("/opt/ocean-campus/current").resolve(strict=True)
    if parent.parent!=releases or "sha256:"+sha((parent/"release.json").read_bytes())!=PARENT:
        raise RuntimeError("Production parent changed; rebase and verify the candidate")
    with ZipFile(delta) as archive:
        if len(archive.namelist())!=len(FILES) or set(archive.namelist())!=FILES:
            raise ValueError("Unexpected delta members")
        raw = archive.read("release.json")
        if sha(raw)!=version:
            raise ValueError("Candidate identity mismatch")
        manifest = json.loads(raw)
        old = json.loads((parent/"release.json").read_bytes())
        if manifest["parent_release_id"]!=PARENT or manifest["region_days"]!=old["region_days"]:
            raise ValueError("Parent or audience differs")
        untouched = {k:v for k,v in old["files"].items() if k not in FILES}
        if untouched!={k:v for k,v in manifest["files"].items() if k not in FILES}:
            raise ValueError("Unexpected data or route changes")
        target = releases/version[:16]
        if not target.exists():
            with tempfile.TemporaryDirectory(dir=releases) as tmp:
                path = Path(tmp)/"site"
                shutil.copytree(parent, path, copy_function=os.link,ignore=shutil.ignore_patterns("__pycache__"))
                for name in sorted(FILES):
                    data = archive.read(name)
                    if name!="release.json" and sha(data)!=manifest["files"][name]:
                        raise ValueError("Incorrect delta member")
                    final = path/name
                    with tempfile.NamedTemporaryFile(dir=final.parent,delete=False) as stream:
                        stream.write(data)
                    os.chmod(stream.name,0o644)
                    os.replace(stream.name,final)
                path.rename(target)
        if sha((target/"release.json").read_bytes())!=version:
            raise ValueError("Candidate directory identity mismatch")
    unit = "ocean-ai-candidate-"+version[:12]
    if subprocess.run(["systemctl","is-active","--quiet",unit]).returncode:
        import socket
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1",port))==0:
                raise RuntimeError("Candidate port already in use")
        subprocess.run(["systemd-run","--quiet","--unit="+unit,"--property=User=www-data",
                        "--property=NoNewPrivileges=yes","--property=WorkingDirectory="+str(target),
                        "--property=EnvironmentFile=/etc/ocean-campus/ai.env",
                        "--property=MemoryMax=360M","--property=CPUQuota=75%","--property=TasksMax=48",
                        "--setenv=PYTHONPATH="+str(target/"backend"),"--setenv=PYTHONDONTWRITEBYTECODE=1",
                        "/opt/ocean-campus/runtime-34880855/bin/python","-m","uvicorn","server:app",
                        "--host","127.0.0.1","--port",str(port)],check=True)
    for attempt in range(40):
        try:
            with urlopen(f"http://127.0.0.1:{port}/api/release",timeout=3) as response:
                actual = json.load(response)["release_id"]
            if actual!="sha256:"+version:
                raise RuntimeError("Running service differs")
            print(json.dumps(dict(release=actual,port=port,unit=unit,production=PARENT)))
            return
        except OSError:
            if attempt==39: raise
            time.sleep(1)


def stage(directory, identity, port, config):
    directory=directory.resolve(strict=True)
    target=re.search(r"admin@[0-9.]+",(config/"reconnect.ps1").read_text(encoding="utf-8-sig")).group()
    auth=["-o","BatchMode=yes","-o","ConnectTimeout=10","-o","IdentitiesOnly=yes","-o","StrictHostKeyChecking=yes",
          "-o","UserKnownHostsFile="+str(config/"verified-host"),"-i",str(identity.resolve(strict=True))]
    def ssh(command):
        return subprocess.check_output(["ssh",*auth,target,command],text=True).strip()
    version=sha((directory/"release.json").read_bytes())
    folder=ssh("mktemp -d /tmp/ocean-ai-stage.XXXXXXXX")
    if not re.fullmatch(r"/tmp/ocean-ai-stage\.[A-Za-z0-9]+",folder):
        raise ValueError("Unknown staging location")
    with tempfile.TemporaryDirectory() as tmp:
        delta=Path(tmp)/"ai.delta.zip"
        with ZipFile(delta,"x",ZIP_DEFLATED) as z:
            for name in sorted(FILES): z.write(directory/name,name)
        subprocess.run(["scp","-q",*auth,str(delta),__file__,target+":"+folder+"/"],check=True)
    command=["sudo","-n","python3",folder+"/stage_ai_candidate.py","--port",str(port),"--remote",folder+"/ai.delta.zip",version]
    print(ssh(shlex.join(command)))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",nargs="?",type=Path)
    parser.add_argument("--remote",nargs=2)
    parser.add_argument("--identity",type=Path,help="Enrolled Qingdao SSH identity on the operator's machine")
    parser.add_argument("--config",type=Path,default=ROOT/"outputs/cloud-preview-local")
    parser.add_argument("--port",choices=(18321,18322),default=18321,type=int)
    args=parser.parse_args()
    if args.remote: remote(*args.remote,args.port)
    elif args.directory and args.identity: stage(args.directory,args.identity,args.port,args.config.resolve(strict=True))
    else: parser.error("Expected an extracted candidate directory and --identity")
