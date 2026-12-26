"""Offline check against r1m.pdw, r1q.pdw, r1l.skm, and the new SKM (in order).

Run only the selected display and permission rungs, then both complete macro
sources with simulated register inputs. No panel connection or physical outputs.
"""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from audit_oshsky_r1m import PDW, SKM, checked, indexed, short
from build_oshsky_selective_hmi import macro_mirrors, qs, record, word
from build_oshsky_sound_transfer import address
from prepare_oshsky_manual_reasons import BATCHES, LABELS, TITLE, build
from prepare_oshsky_r1q import CANDIDATE
from validate_oshsky_r1q_panel import HEADER
from validate_oshsky_sound_rearm import SoundCPU
from verify_oshsky_manual_panel import CAPTIONS, rung_names, select


def check_objects(raw, out):
    assert build(raw) == out
    assert len(set(LABELS)) == len(LABELS) == 28
    assert record(out, 7, "Text9006")[-1][39] == TITLE
    assert CAPTIONS[0].encode("utf-16-be") not in out
    for i in range(4):
        for page, name in [(1, f"BB{40065+33*i}"), (7, f"BB{9028+28*i}"),
                           (7, f"NE{9018+28*i}"), (7, f"ND{9022+28*i}"),
                           (7, f"MD{9024+28*i}")]:
            assert record(raw, page, name)[1] == record(out, page, name)[1]
        name = f"MD{9012+28*i}"
        _, obj, a, z, v = record(out, 7, name)
        _, before, b, y, w = record(raw, 7, name)
        assert obj[z:] == before[y:] and obj[:a] == before[:b].replace(qs(CAPTIONS[0]), qs(LABELS[0]))
        assert v[10] == v[23] == f"LW{54600+i}#0#1#100#{54600+i}#LW#1#"
        assert v[22] == f"LW{54600+i}" and int(v[24]) == len(LABELS)
        n = int(v[24])
        assert len(v) == 81 + 22*n
        slots = v[-15*n:]
        assert slots[15:135] == w[-120:]  # Original states 1..8.
        assert all(slots[15*j+1:15*j+15:3] == [s]*5
                   for j, s in enumerate(LABELS))
    assert out.count(word(15) + qs("AlarmWords") + qs("Batch 16-Bit Unsigned Int")) == 1
    for name, start, size in BATCHES:
        native = qs(name)+qs("Batch 16-Bit Unsigned Int")+qs(str(size))+qs("R")+address("R", start)
        packed = f"{name}#Batch 16-Bit Unsigned Int#{size}#R#R#{start}#0:Fatek FB Series:6#1#"
        assert out.count(native) == out.count(packed.encode("utf-16-be")) == 1


def permission_names():
    names = {"20.01", "20.03", "65.62", "70.01–70.04", "95.W003", "95.W030", "95.W031",
             "95.M004", "95.M005", "65.CNF051"}
    names.update(f"95.SD{n:04}" for n in range(25, 29))
    names.update(f"95.{kind}{n:03}" for kind in "AW" for n in range(5, 18))
    for i in range(4):
        names.update(rung_names(i))
        names.update((f"65.CSR{13+5*i:03}", f"65.M{49+7*i:03}", f"65.{53+i}",
                      f"95.AI{21+i}", f"95.M{16+12*i:03}", f"95.M{17+12*i:03}"))
        names.update(f"95.{j+11*i:03}" for j in range(116, 125))
    return names


def networks(original, candidate, extra=()):
    names = permission_names().union(extra)
    order = [short(k) for k in original if short(k) in names]
    assert set(order) == names
    bodies = select(original, order)
    assert bodies == select(candidate, order)
    return bodies


def prepared(**overrides):
    m = SoundCPU()
    m.set(X9=1, X5=1, X6=1, X7=1, M331=1, M102=1, R101=30,
          R2329=27110, R2498=27110, R2499=27110, R3780=27429)
    for i in range(4):
        for bank, base, value in (("X", 1, 1), ("M", 404, 1), ("M", 610, 1),
                                  ("M", 710, 1), ("M", 1620, 1), ("D", 260, 8),
                                  ("R", 2180, 350), ("R", 2190, 350), ("R", 3616, 1)):
            m.set(**{f"{bank}{base+i}": value})
    m.set(**overrides)
    return m


def scan(m, bodies):
    for body in bodies:
        m.execute(body)
    return m


# Format is deliberately independent of the builder's alias descriptors.
INPUTS = (2550, 2551, 2552, 2300, 3780, 3781, 3783, 2350, 3214, 3215,
          *range(2380, 2384), *range(2320, 2324), *range(2394, 2398),
          *range(3796, 3800), *range(3612, 3620), *range(2500, 2514))


def frame(m, link=1, version=32, advance=1, seconds=0):
    return [link, version, advance, seconds, *[int(m.value(f"R{r}")) for r in INPUTS]]


DRIVER = r"""
int main(void) {
    unsigned int link, version, tick, sec, i;
    unsigned short *cells[] = {
        &Aw[0], &Aw[1], &Aw[2], CascadeMode, OshResetStatus, OshResetStatus+1, OshResetStatus+3,
        OshManChannel, OshManStop, OshManStop+1,
        OshManState, OshManState+1, OshManState+2, OshManState+3,
        OshManRole, OshManRole+1, OshManRole+2, OshManRole+3,
        OshManAck, OshManAck+1, OshManAck+2, OshManAck+3,
        OshResetStatus+16, OshResetStatus+17, OshResetStatus+18, OshResetStatus+19,
        Fa+2, Fa+3, Fa+4, Fa+5, Fa+6, Fa+7, Fa+8, Fa+9,
        Te, Te+1, Te+2, Te+3, Te+4, Te+5, Te+6, Te+7, Te+8, Te+9, Te+10, Te+11, Te+12, Te+13
#ifdef MANUAL_NOTICE
        , OshManState+4, OshManState+5, OshManState+6, OshManState+7, OshManState+8
#endif
#ifdef MANUAL_READBACK
        , OshManState+9, OshManState+10, OshManState+11, OshManState+12, OshManState+13
#endif
    };
    Co[0]=27110; Fa[0]=27428; Fa[1]=65530;
    for (i=0;i<4;i++) Fa[14+i]=1;
    while (scanf("%u%u%u%u",&link,&version,&tick,&sec)==4) {
        for (i=0;i<sizeof(cells)/sizeof(cells[0]);i++) assert(scanf("%hu",cells[i])==1);
        LocalBit[60107]=link; Aw[4]=version; Fa[1]+=tick;
        LocalWord[60000]=(sec/10)*16+sec%10;
        Macro_main(NULL);
        for(i=0;i<DISPLAY_WORDS;i++) printf("%hu ",LocalWord[54600+i]);
        /* Compare every other local word, bit and the service output. */
        for(i=0;i<65536;i++) {
            if ((i<54600 || i>=54600+DISPLAY_WORDS) && LocalWord[i]) printf("W%u=%hu ",i,LocalWord[i]);
            if (LocalBit[i]) printf("B%u=%hu ",i,LocalBit[i]);
        }
        printf("A%hu\n",Ack);
    }
}
"""


MANUAL_HEADER = HEADER + """
static unsigned short OshManChannel[1], OshManStop[2], OshManState[4], OshManRole[4], OshManAck[4];
"""


NOTICE_HEADER = "#define MANUAL_NOTICE 1\n" + MANUAL_HEADER.replace("OshManState[4]", "OshManState[9]")


def run_macro(raw, frames, *, home=False, notice=False, readback=False):
    header = NOTICE_HEADER if notice else MANUAL_HEADER
    if readback:
        header = "#define MANUAL_READBACK 1\n" + NOTICE_HEADER.replace("OshManState[9]", "OshManState[14]")
    count = 8 if home else 4
    first, second = macro_mirrors(raw)
    assert first == second
    macro = first[4:].decode("utf-16-be").replace("\r", "")
    with TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "MacroInit.h").write_text(header, encoding="utf-8")
        (root / "main.c").write_text(macro + DRIVER, encoding="utf-8")
        exe = root / "panel"
        subprocess.run(["gcc", "-std=c11", "-O1", f"-DDISPLAY_WORDS={count}", "-fsanitize=undefined,bounds",
                        "-fno-sanitize-recover=all", "main.c", "-o", exe], cwd=root, check=True)
        data = "\n".join(" ".join(map(str, row)) for row in frames)
        lines = subprocess.check_output([exe], text=True, input=data+"\n", timeout=30).splitlines()
        assert len(lines) == len(frames)
        return [(list(map(int, row[:count])), row[count]) for row in (line.split(maxsplit=count) for line in lines)]


def scenarios(bodies):
    frames, expected = [], []

    def add(cpu, labels, **sampling):
        labels = labels if isinstance(labels, list) else [labels]*4
        # Every displayed Ready must already be permitted by the saved rung.
        for i, code in enumerate(labels):
            if code == 6:
                assert cpu.value(f"M{1530+i}") and cpu.value(f"R{2380+i}") == 6
        frames.append(frame(cpu, **sampling))
        expected.append(labels)

    def model(**kwargs):
        return scan(prepared(**kwargs), bodies)

    ready = model()
    add(ready, 0)  # First legitimate heartbeat is only the baseline.
    add(ready, 6)
    for case, code in [
        (dict(R2498=0), 9), (dict(R2499=0), 9), (dict(X8=1), 10), (dict(X9=0), 11),
        (dict(X9=0, X8=1), 12), (dict(X5=0), 13), (dict(X6=0), 14), (dict(X7=0), 15),
        (dict(R101=1199), 6), (dict(R101=1200), 16), (dict(M331=0), 17),
        (dict(M311=1), 23), (dict(M740=1), 27), (dict(X5=0, X6=0, X7=0), 13),
    ]:
        add(model(**case), code)

    for i in range(4):
        hold = {f"D{3601+i}": 1}
        for case, code in [
            ({f"R{2180+i}": 0}, 1), ({f"X{1+i}": 0}, 2), ({f"M{610+i}": 0}, 3),
            ({f"M{710+i}": 0}, 4), ({f"M{1620+i}": 0}, 5), ({f"R{2190+i}": 32768}, 5),
            ({f"Y{1+i}": 1}, 7), ({f"M{1624+i}": 1}, 8),
            (dict(hold, R3781=2, R3783=i+1), 18),
            ({**hold, f"R{3616+i}": 0, f"R{3612+i}": 9}, 19),
            ({**hold, f"R{3612+i}": 9}, 20), (hold, 21), (dict(M696=1, D251=i+1), 22),
            ({f"M{384+i}": 1}, 24 if i == 3 else 25),
        ]:
            m = model(**case)
            assert not m.value(f"M{1530+i}")
            add(m, [6]*i + [code] + [6]*(3-i))
        # Mixed asynchronous inputs must never advertise Ready.
        for base, value, code in [(3796, 1, 26), (2320, 8, 26), (2394, 0, 26),
                                  (3796, 2, 27), (2380, 65535, 27)]:
            m = model()
            m.set(**{f"R{base+i}": value})
            add(m, [6]*i + [code] + [6]*(3-i))

    m = model(M384=1)
    m.set(R2320=0)
    add(m, [27, 6, 6, 6])
    m.set(R2320=5, R3612=9)
    add(m, [20, 6, 6, 6])
    for mask in range(64):
        m = prepared()
        labels = [6]
        for j in range(3):
            ok, link = (mask >> j) & 1, (mask >> (3+j)) & 1
            m.set(**{f"X{2+j}": ok, f"M{611+j}": link})
            labels.append(2 if not ok else 3 if not link else 6)
        add(scan(m, bodies), labels)

    # Only no. 1 powered. The native fault publisher's current code and
    # validity are independent inputs. CNF051 drives the retained PLC latch.
    m = prepared(X2=0, X3=0, X4=0, M611=0, M612=0, M613=0)
    add(scan(m, bodies), [6, 2, 2, 2])
    m.set(M1744=1, R2801=9, R3612=9)
    scan(m, bodies)
    assert m.value("D3601") == 1
    add(scan(m, bodies), [20, 2, 2, 2])
    m.set(R2801=0, R3612=0)
    for _ in range(3):
        scan(m, bodies)
        assert m.value("R3796") == 1 and m.value("R2380") == 0 and not m.value("M1530")
        add(m, [21, 2, 2, 2])
    add(m, 0, link=0)
    add(ready, 0)
    add(ready, 6, seconds=59)
    add(ready, 0, advance=0, seconds=2)
    add(m, [21, 2, 2, 2], seconds=3)
    add(m, 0, version=31)
    add(ready, 0)
    add(ready, 6)
    return frames, expected


def verify(base, candidate, source, project):
    raw, out = checked(source, SKM), project.read_bytes()
    check_objects(raw, out)
    bodies = networks(indexed(checked(base, PDW))[1], indexed(checked(candidate, CANDIDATE))[1])
    frames, expected = scenarios(bodies)
    baseline, actual = run_macro(raw, frames), run_macro(out, frames)
    for n, ((unused, old), (codes, new)) in enumerate(zip(baseline, actual)):
        assert old == new and unused == [0]*4, ("other HMI data changed", n)
        assert codes == expected[n], (n, frames[n], codes, expected[n])
    assert {v for row in expected for v in row} == set(range(len(LABELS)))
    print(f"{len(bodies)} shared rungs, {len(frames)} frames, {len(frames)*4} captions, "
          f"all {len(LABELS)} states. Other simulated local words/bits and BootAck identical.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    verify(*map(Path, sys.argv[1:]))
