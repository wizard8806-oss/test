var
  TrialPending: Boolean;
  TrialDelayID: Cardinal;
  TrialGeneration: Integer;

procedure RadioTrialCancel;
begin
  if not TrialPending then Exit;
  TrialPending := False;
  RemoveDelay(TrialDelayID);
end;

procedure RadioTrialTick(AllowRetry: Boolean);
var CopyFailed: Boolean;
begin
  RadioTrialCancel;
  RadioTrialReadOnce(CopyFailed);
  if (not AllowRetry) or (not CopyFailed) then Exit;
  if TrialGeneration = 2147483647 then TrialGeneration := 0;
  Inc(TrialGeneration);
  TrialDelayID := RunDelay(250, TrialGeneration);
  TrialPending := True;
end;

function RadioTrialDelay(AID: Cardinal; ATag: Integer): Boolean;
var CopyFailed: Boolean;
begin
  Result := False;
  if (not TrialPending) or (AID <> TrialDelayID) or
     (ATag <> TrialGeneration) then Exit;
  TrialPending := False;
  RadioTrialReadOnce(CopyFailed);
  Result := True;
end;
