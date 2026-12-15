"""Build a separate Radio03 diagnostic script. No connection, task or service changes."""
import argparse
import hashlib
import subprocess
import tempfile
from pathlib import Path

BASE = "2ac5d78a66546c4bd76ff330d0f9210f239f7d8fd259bdf25e0f8666ba281870"
PATCH = "156f9d4d1a0d413ea47794565f22cc56074d125c3d609dd2191aad15b47196d4"
SOURCE = "542c57549222571490e6fc2448128c2277dd723ba9a27869f24d4dc7910220b2"
TARGET = "5e6b045cf5ff2e5deaa3863159e54369280cedce474f7760c354246d8730492e"

# Publish only after radio.txt has been replaced. The run ID distinguishes
# identical sequence numbers across process restarts. Keep the last failure.
DETAIL = """ if($command -in 78,123,131,148 -and
    ($code -cin 'MODEM_AUTH_REQUIRED','MODEM_AUTH_REJECTED','MODEM_COMMAND_ERROR' -or
     $code -ceq ('MODEM_TIMEOUT_CMD'+$command))){
  try{
   $path=Join-Path $svcDir 'radio-command-last.txt'
   $line='UTC='+[DateTime]::UtcNow.ToString('o')+' RUN='+$svcRun+' SEQ='+$svcPub.Seq+' CMD='+$command+' STATUS='+$code
   [IO.File]::WriteAllText($svcTemp,$line,[Text.UTF8Encoding]::new($false))
   if([IO.File]::Exists($path)){[IO.File]::Replace($svcTemp,$path,[NullString]::Value)}else{[IO.File]::Move($svcTemp,$path)}
  }catch{}
 }
"""


def with_transport_detail(base):
    patch = Path(__file__).resolve().parents[1] / "docs/reports/assets/oshsky-collector03-diagnostic.patch"
    delta = patch.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(delta).hexdigest() != PATCH:
        raise ValueError("Unexpected transport patch")
    with tempfile.TemporaryDirectory(prefix="radio03-") as work:
        copy = Path(work) / "Run-Radio-Service-Collector-03.ps1"
        copy.write_bytes(base)
        subprocess.run(["git", "-c", "core.autocrlf=false", "apply", "--no-index", "-p3", "-"],
                       cwd=work, input=delta, check=True)
        return copy.read_bytes()


def build(source):
    if hashlib.sha256(source).hexdigest() == BASE:
        source = with_transport_detail(source)
    if hashlib.sha256(source).hexdigest() != SOURCE:
        raise ValueError("Expected the reviewed base or diagnostic Radio03 script")
    text = source.decode("ascii")

    def replace(old, new):
        nonlocal text
        if text.count(old) != 1:
            raise ValueError("Unexpected Radio03 source layout")
        text = text.replace(old, new)

    replace(' public string LastTransportDetail="";',
            ' public string LastTransportDetail="";\n public int FailedCommand;')
    ask = " byte[] Ask(int cmd,int action,byte[] data,int reply){"
    replace(ask, ask + "\n  FailedCommand=0;")
    for check in ("response==65535&&action==4&&b[1]==5",
                  "response==65535&&b[4]>=3&&(b[5]|b[6]<<8)==cmd"):
        start = "if(" + check + ")"
        old = text[text.index(start):text.index(";", text.index(start))+1]
        replace(old, start + "{FailedCommand=cmd;" + old[len(start):].strip() + "}")
    replace('}LastTransportDetail="cmd="+cmd', '}FailedCommand=cmd;LastTransportDetail="cmd="+cmd')
    replace("[long]$mv,[string]$code){", "[long]$mv,[string]$code,[int]$command=0){")
    marker = " try{[IO.File]::WriteAllText($svcStatus,"
    replace(marker, DETAIL + marker)
    replace("  $state=0;$sample=", "  $failedCommand=0;$state=0;$sample=")
    marker = "   if($null -ne $svcClient -and $svcClient.LastTransportDetail)"
    replace(marker, "   if($null -ne $svcClient){$failedCommand=$svcClient.FailedCommand}\n" + marker)
    publish = "  Publish-ServiceRadio $state $sample $signal $rat $mv $code"
    replace(publish, publish + " $failedCommand")
    result = text.encode("ascii")
    if hashlib.sha256(result).hexdigest() != TARGET:
        raise ValueError("Unexpected output hash")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("diagnostic", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.suffix.lower() != ".ps1" or args.out.is_symlink():
        parser.error("Use a new private .ps1 file")
    data = build(args.diagnostic.read_bytes())
    with args.out.open("xb") as stream:
        stream.write(data)
    if args.out.read_bytes() != data:
        raise ValueError("Saved diagnostic differs")
    print(hashlib.sha256(data).hexdigest())
