"""Execute the saved native Reset handlers with memory-only data and write sinks."""
from pathlib import Path
import argparse
import subprocess
import tempfile
from patch_oshsky_scada_radio_reader import parse_scripts
from build_oshsky_one_click_scada import object_record
import struct


def check(project,compiler,units):
    rows=parse_scripts((project/"Scripts/Scripts.ssc").read_bytes())
    scripts={name:"\n".join(lines) for _,name,_,lines in rows}
    lookup={name:uid for uid,name,_,_ in rows}
    pages=(project/"Pages.spg").read_bytes()
    for i in range(1,5):
        for obj in (f"StationReset{i}",f"R3Reset{i}"):
            _,body,_,_=object_record(pages,obj)
            assert struct.unpack_from("<q",pages,body+84)[0]==lookup[f"R3Reset{i}_OnClick"]
    station=scripts["StationDiagnostics"]
    start=station.index("var\n  ResetDraftClient")
    decl=station[start:station.index("  ResetHadLink: Boolean;",start)+len("  ResetHadLink: Boolean;")]
    if "  ResetHadLink: Boolean;\n  ResetNotice: string;" in station:
        decl+="\n  ResetNotice: string;"
    reset=station[station.index("function ResetLive("):station.index("function RemoteCodeValid(")]
    events=[f"procedure R3Reset{i}_OnClick;\n"+scripts[f"R3Reset{i}_OnClick"].strip().removesuffix(".")+";" for i in range(1,5)]
    fixture=(Path(__file__).parent/"fixtures/oshsky-selective-scada-host.pas.in").read_text("utf-8")
    fixture=fixture[:fixture.index("var i:Integer; base: string;")]
    fixture=fixture.replace("@@DECL@@",decl+"\n  "+", ".join([f"{prefix}{i}" for prefix in ("R3Reset","StationReset") for i in range(1,5)])+": record Visible:Boolean; end;")
    fixture=fixture.replace("@@RESET@@",reset).replace("@@CLICKS@@","\n".join(events))
    fixture += """
var i, BeforePrepares, BeforeCommits:Integer; base:string;
begin
  Data:=TStringList.Create; PrepareSink:=NewSink('ResetScadaPrepare'); ConfirmSink:=NewSink('ResetScadaConfirm');
  CurrentClient:='A'; CurrentName:='Operator A'; CurrentID:=3; Route:=1;
  P('MapVersion',32);P('PlcSchemaVersion',27110);P('PlcAliveCounter',111);
  P('ResetVersion',27429);P('FaultExportVersion',27428);
  for i:=1 to 4 do begin
    base:='Vfd'+IntToStr(i)+'Fault';P(base+'Sequence',11);P(base+'OwnFresh',1);P(base+'Confirmed',9);
    State(6,2,i,i-1,9,4);OshResetObserve;
    case i of 1:R3Reset1_OnClick;2:R3Reset2_OnClick;3:R3Reset3_OnClick;4:R3Reset4_OnClick; end;
    OshResetObserve;OshResetPrepare(i,CurrentClient,CurrentName,CurrentID);
    Check((PrepareSink.Writes=i) and (ConfirmSink.Writes=i-1),'one prepare, stale terminal');
    CurrentClient:='';CurrentName:='timer';CurrentID:=-1;
    State(1,2,i,i,9,0);OshResetObserve;OshResetObserve;
    Check((ConfirmSink.Writes=i) and (ConfirmSink.Last=i),'new ticket, exactly one commit');
    State(6,2,i,i,9,9);OshResetObserve;
    Check(Pos('Operator A',LastLog)>0,'captured click actor');
    Check(Pos('Авария сохранилась',R3ResetStatus.Text)>0,'persistent fault');
    CurrentClient:='A';CurrentName:='Operator A';CurrentID:=3;
  end;
  R3Reset4_OnClick;Route:=0;OshResetObserve;Route:=1;State(1,2,4,5,9,0);OshResetObserve;
  Check(ConfirmSink.Writes=4,'no reconnect replay');
  State(6,2,4,5,9,4);OshResetObserve;R3Reset4_OnClick;SpControlSeconds:=31;OshResetObserve;
  State(1,2,4,6,9,0);OshResetObserve;Check(ConfirmSink.Writes=4,'expired intent');
  State(6,2,4,6,9,4);OshResetObserve;R3Reset4_OnClick;State(1,1,4,7,9,0);OshResetObserve;
  Check(ConfirmSink.Writes=4,'foreign owner');
  State(5,1,4,7,9,0);P('Vfd4FaultConfirmed',0);OshResetObserve;
  Check(not StationReset4.Visible,'zero hides');P('Vfd4FaultConfirmed',9);OshResetObserve;
  Check(StationReset4.Visible and (ConfirmSink.Writes=4),'returned fault without replay');
  P('Vfd4FaultOwnFresh',0);OshResetObserve;Check(not StationReset4.Visible,'bad quality hides');
  P('Vfd1FaultConfirmed',0);P('Vfd1FaultOwnFresh',1);P('ResetInhibit1',1);
  State(9,2,1,7,0,0);OshResetObserve;
  Check(R3Reset1.Visible and not StationReset1.Visible,'retained inhibit: diagnostic only');
  BeforePrepares:=PrepareSink.Writes;BeforeCommits:=ConfirmSink.Writes;
  R3Reset1_OnClick;State(1,2,1,8,0,0);OshResetObserve;OshResetObserve;
  Check((PrepareSink.Writes=BeforePrepares+1) and (ConfirmSink.Writes=BeforeCommits+1),
        'zero-code reconcile: exactly one request');
  State(9,2,1,8,0,14);P('ResetInhibit1',0);OshResetObserve;
  Check(not R3Reset1.Visible and not StationReset1.Visible,'released inhibit hides both');
  Writeln('PASS native SCADA four targets, actor, timeout, reconnect, stale terminal, failure and return.');
end.
"""
    if "  ResetNotice: string;" in decl:
        marker="SpControlSeconds:=31;OshResetObserve;"
        assert fixture.count(marker)==1
        fixture=fixture.replace(marker,marker+"Check(Pos('истекло',R3ResetStatus.Text)>0,'timeout must supersede old result');")
    with tempfile.TemporaryDirectory(prefix="oshsky-one-click-TEST_ONLY-") as directory:
        path=Path(directory)/"CheckReset.pas"
        path.write_text(fixture,encoding="utf-8")
        subprocess.run([str(compiler),"-Mdelphi","-Cr","-Co",*(f"-Fu{u}" for u in units),path.name],cwd=directory,check=True)
        subprocess.run([str(path.with_suffix(".exe"))],cwd=directory,check=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("project",type=Path)
    parser.add_argument("compiler",type=Path)
    parser.add_argument("units",nargs="+",type=Path)
    args=parser.parse_args()
    check(args.project,args.compiler,args.units)
