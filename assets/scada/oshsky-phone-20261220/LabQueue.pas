{ LAB_A, TEST_ONLY. One writer. Call after closing the live snapshot.
  RunId and Seq are the same as in the source. All measurements use 1/1000. }
function LabValue(Valid: Boolean; Thousandths: Int64): string;
begin
  if Valid then Result := IntToStr(Thousandths) else Result := '-';
end;

function LabEnqueue(RunId, Seq, ObservedUtcMs: Int64;
  Pressure, Accepted, Hz1, Amp1, Hz2, Amp2, Hz3, Amp3, Hz4, Amp4: string): Boolean;
var
  Key, Name, Line: string;
begin
  Result := False;
  if (RunId <= 0) or (Seq < 0) or (ObservedUtcMs < 1000000000000) or
     (ObservedUtcMs > 9999999999999) then Exit;
  Key := IntToStr(RunId) + '_' + IntToStr(Seq);
  Name := 'oshq_' + Key + '.txt';
  Line := 'Q1|' + Key + '|' + IntToStr(ObservedUtcMs) + '|' + Pressure + '|' + Accepted
       + '|' + Hz1 + '|' + Amp1 + '|' + Hz2 + '|' + Amp2 + '|' + Hz3 + '|' + Amp3
       + '|' + Hz4 + '|' + Amp4 + '|END' + Key;
  try
    if FileExists(Name, '') then Exit;
    if not TextFileOpen(Name, '', fomRewrite, fcpUTF8) then Exit;
    try
      TextFileWriteLn(Line);
    finally
      TextFileClose;
    end;
    Result := True;
  except
    Result := False;
  end;
end;
