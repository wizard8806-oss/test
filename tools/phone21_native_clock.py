from hashlib import sha256


def patch(raw):
    if sha256(raw).hexdigest() != "23109aa86788ef055188a5b42c113af84360bd623e51ce182b467dcd91badfe0":
        raise ValueError("Expected the checked LAB_B TEST_ONLY script")
    b = bytearray(raw)
    for i, s in [(21129, "MobEvent.Text:=Stamp+' #'+Seq+' '+Alert;"),
                 (21493, "MobPlc.Text:='#'+Seq+' '+IntToStr(Trunc(LiveAge))+'s '+Stamp;")]:
        n = int.from_bytes(b[i-4:i], "little")
        if len(s) > n:
            raise ValueError("Native field length")
        b[i:i+2*n] = s.ljust(n).encode("utf-16le")
    return bytes(b)
