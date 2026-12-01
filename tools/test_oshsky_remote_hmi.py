"""Execute the actual saved HMI read-only status routine against local inputs."""
import argparse
from pathlib import Path
import subprocess
import tempfile

from build_native_merge_r16 import macro_mirrors
from verify_oshsky_reset_hmi_words import verify


def check(project, compiler):
    raw = Path(project).read_bytes()
    verify(raw)
    first, second = macro_mirrors(raw)
    assert first == second
    src = first[4:].decode("utf-16-be").replace("\r", "")
    start = src.index("static void OshRemoteContract(IN *p)")
    end = src.index("void Macro_main(IN *p)", start)
    routine = src[start:end]
    for forbidden in ("BootAck", "OshResetStatus", "LocalBit[800]", "M380", "R3790"):
        assert forbidden not in routine
    host = r"""
#include <assert.h>
#include <stdio.h>
typedef int IN;
static unsigned short LocalWord[65536], CascadeBlock[6], OshContract[1];
static unsigned short OshRemoteStatus[10], MapVersion;
static unsigned char LocalBit[65536];
static unsigned short InfoBCD(unsigned short x) { return ((x >> 4) & 15)*10+(x & 15); }
@@ROUTINE@@
int main(void) {
    OshRemoteContract(0); assert(LocalWord[54800]==0);
    LocalBit[60107]=1; MapVersion=32; OshContract[0]=27110;
    CascadeBlock[0]=27402; CascadeBlock[5]=1; OshRemoteStatus[8]=1;
    LocalWord[60000]=0x58;
    OshRemoteContract(0); assert(LocalWord[54800]==0);
    CascadeBlock[5]=2; OshRemoteStatus[8]=2; OshRemoteContract(0); assert(LocalWord[54800]==1);
    OshRemoteStatus[2]=27432; OshRemoteStatus[3]=0;
    OshRemoteContract(0); assert(LocalWord[54800]==2);
    OshRemoteStatus[3]=1; OshRemoteContract(0); assert(LocalWord[54800]==3);
    OshRemoteStatus[3]=5; OshRemoteContract(0); assert(LocalWord[54800]==4);
    OshRemoteStatus[3]=6; OshRemoteContract(0); assert(LocalWord[54800]==5);
    OshRemoteStatus[3]=9; OshRemoteContract(0); assert(LocalWord[54800]==1);
    OshRemoteStatus[3]=0;
    LocalWord[60000]=0x59; OshRemoteContract(0); assert(LocalWord[54800]==2);
    LocalWord[60000]=0; OshRemoteContract(0); assert(LocalWord[54800]==2);
    LocalWord[60000]=1; OshRemoteContract(0); assert(LocalWord[54800]==0);
    CascadeBlock[5]=3; OshRemoteStatus[8]=3; OshRemoteContract(0); assert(LocalWord[54800]==2);
    LocalBit[60107]=0; OshRemoteContract(0); assert(LocalWord[54800]==0);
    LocalBit[60107]=1; OshRemoteContract(0); assert(LocalWord[54800]==0);
    CascadeBlock[5]=4; OshRemoteStatus[8]=4; OshRemoteContract(0); assert(LocalWord[54800]==2);
    /* A retained matching version must not borrow an old PLC's common clock. */
    for (unsigned int second=2;second<=5;second++) {
        LocalWord[60000]=(unsigned short)second;
        CascadeBlock[5]++;
        OshRemoteContract(0);
    }
    assert(LocalWord[54800]==0);
    OshRemoteStatus[8]++; OshRemoteContract(0); assert(LocalWord[54800]==2);
    MapVersion=31; OshRemoteContract(0); assert(LocalWord[54800]==0);
    MapVersion=32; OshContract[0]=0;
    OshRemoteContract(0); assert(LocalWord[54800]==0);
    puts("PASS saved HMI: phases, old version, stale heartbeat, minute wrap, loss/recovery, map/schema, read-only");
    return 0;
}
""".replace("@@ROUTINE@@", routine)
    with tempfile.TemporaryDirectory(prefix="oshsky-remote-HMI-TEST_ONLY-") as tmp:
        source = Path(tmp)/"remote.c"
        source.write_text(host, encoding="utf8")
        exe = Path(tmp)/"remote.exe"
        subprocess.run([str(compiler), "-std=c99", "-Wall", "-Wextra", str(source), "-o", str(exe)],
                       check=True, timeout=60)
        subprocess.run([str(exe)], check=True, timeout=20)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--compiler", type=Path, default=Path("gcc"))
    args = parser.parse_args()
    check(args.project, args.compiler)
