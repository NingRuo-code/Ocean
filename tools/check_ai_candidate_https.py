"""On Qingdao, verify a candidate behind an isolated loopback TLS listener and the approved IP cert."""
import argparse
from ipaddress import IPv4Address
import json
from pathlib import Path
import socket
import subprocess
import tempfile
import time


def check(host, port, gate):
    with tempfile.TemporaryDirectory(prefix="ocean-ai-nginx-") as tmp:
        root=Path(tmp)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1",0))
            tls_port=listener.getsockname()[1]
        locations=(Path("/etc/nginx/ocean-campus/viewer.inc").read_text()+gate).replace(
            "127.0.0.1:18310", f"127.0.0.1:{port}")
        cert="/etc/letsencrypt/live/ocean-campus-ip"
        conf=root/"qa.conf"
        conf.write_text(f"pid {root}/nginx.pid; error_log {root}/errors.log; events {{}} "
                        f"http {{ access_log off; server {{ listen 127.0.0.1:{tls_port} ssl; "
                        f"ssl_certificate {cert}/fullchain.pem; ssl_certificate_key {cert}/privkey.pem; "
                        +locations+"} }")
        args=["nginx","-p",tmp,"-c",str(conf)]
        subprocess.run(args+["-t"],check=True,capture_output=True)
        proc=subprocess.Popen(args+["-g","daemon off;"],stderr=subprocess.DEVNULL)
        try:
            def fetch(path,body=None,only_status=False):
                cmd=["curl","--noproxy","*","--silent","--show-error","--max-time","90","--connect-to",
                     f"{host}:443:127.0.0.1:{tls_port}",f"https://{host}"+path]
                if only_status: cmd+=["-o","/dev/null","-w","%{http_code}"]
                if body is not None: cmd+=["-H","Content-Type: application/json","--data-binary",json.dumps(body)]
                return subprocess.check_output(cmd).decode()
            for attempt in range(40):
                with socket.socket() as probe:
                    if probe.connect_ex(("127.0.0.1",tls_port))==0: break
                if attempt==39: raise RuntimeError("Isolated nginx did not start")
                time.sleep(.1)
            version=json.loads(fetch("/api/release"))["release_id"]
            events=[json.loads(line) for line in fetch("/api/ai/chat",{"question":"9 月 2 日主圈推荐准吗？"}).splitlines()]
            if events[0]["value"]!=version or not any("6168" in e["value"]["text"] for e in events if e["type"]=="evidence"):
                raise ValueError("Candidate recommendation did not match")
            if fetch("/api/ai/chat",only_status=True)!="403" or fetch("/api/selection/plans",{},True)!="403":
                raise ValueError("Method isolation failed")
            return dict(release_id=version,tls_certificate_verified=True,listener="isolated-loopback",
                        chat_post=200,chat_get=403,other_post=403,observed_cell=6168,model_status=events[-1]["value"])
        finally:
            proc.terminate()
            proc.wait(8)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host",type=IPv4Address)
    parser.add_argument("port",type=int,choices=(18321,18322))
    parser.add_argument("chat_location",type=Path)
    args=parser.parse_args()
    print(json.dumps(check(args.host,args.port,args.chat_location.read_text())))
