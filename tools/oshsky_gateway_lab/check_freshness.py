"""Emit a Pascal test of the actual pair UI freshness predicate. No I/O to OPC."""
from pathlib import Path

src = Path(__file__).resolve().parents[2] / "assets/scada/oshsky-pair-v3/PairState.pas"
code = src.read_text(encoding="utf-8")
if code.count("function PairProgress(") != 1 or code.count("function PairLive(") != 1:
    raise ValueError("Expected one freshness function")
print("""program CheckFresh;
var
  PairSteps: array[0..5] of Integer;
  PairLast: array[0..5] of Int64;
  PairSampleAt, PairMoveAt: array[0..5] of Double;
  I, Checks: Integer;""")
print(code[code.index("function PairProgress("):code.index("function PairLive(")])
print("""
procedure Sample(Time: Double; Value: Integer; Good, Live: Boolean);
begin
  Inc(Checks);
  if PairProgress(0,Good,Value,Time)<>Live then begin
    writeln('Failure at check ',Checks);
    Halt(1);
  end;
end;

procedure Baseline;
begin
  PairSteps[0]:=0;
  Sample(4,2994,True,False);
  Sample(10,3000,True,True);
end;

procedure Poll;
begin
  Baseline;
  for I:=11 to 20 do Sample(I,3000,True,True);
end;

begin
  { Repetition does not restart the movement timer. }
  Poll;
  Sample(20.23,3000,True,True);
  Sample(25,3000,True,False);

  { One delayed advance can restart it if quality stayed good. }
  Poll;
  Sample(20.23,3001,True,True);
  Sample(25,3001,True,True);
  Sample(35,3001,True,True);
  Sample(35.24,3001,True,False);

  { First value after a visible quality failure is only a reference. }
  Poll;
  Sample(20.1,-1,False,False);
  Sample(20.23,3001,True,False);
  Sample(20.41,3011,True,True);

  { If the client only observed the fresh value, it still needs a change. }
  Poll;
  Sample(20.1,-1,False,False);
  Sample(20.41,3011,True,False);
  Sample(21,3011,True,False);
  Sample(27,3018,True,True);

  { A break in evaluation longer than 10 s resets the reference as well. }
  Baseline;
  Sample(20.23,3001,True,False);
  Sample(20.41,3011,True,True);

  { An implausible jump or a backward sample does not count as progress. }
  Poll;
  Sample(20.23,3061,True,False);
  Poll;
  Sample(20.23,2999,True,False);
  { Relative times from the 29 Dec 10:55:57 gap. Polling once a second
    between the observed values is a fixture, not a GUI recording. }
  PairSteps[0]:=0;
  Sample(0,34119,True,False);
  Sample(7.177,34126,True,True);
  for I:=1 to 1441 do Sample(7.177+I,34126,True,I<15);
  Sample(1448.962,35569,True,False);
  Sample(1456.029,35576,True,True);
  PairSteps[0]:=0;
  Sample(0,34119,True,False);
  Sample(7.177,34126,True,True);
  Sample(8.177,-1,False,False);
  Sample(1448.962,35569,True,False);
  Sample(1456.029,35576,True,True);
  writeln('PASS ',Checks,' checks');
end.""")
