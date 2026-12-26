var
  BenchSpOwner: string;
  BenchSpUser, BenchSpTarget, BenchSpBase, BenchSpMode: Int64;
  BenchSpAt: Double;

procedure BenchCancelDraft;
begin
  BenchSpOwner:=''; BenchSpUser:=-1; BenchSpTarget:=-1;
  BenchSpDraft.Text:='—'; BenchSpApply.Enabled:=False;
end;

procedure BenchConnected;
begin
  BenchCancelDraft;
  BenchOshRemoteClientConnected;
end;

function BenchSpGate(var Command: TM_Variable; var Working, Mode: Int64): Boolean;
var WordValue, Version: Int64;
begin
  Result:=False;
  Command:=nil;
  if not BenchFresh then Exit;
  if not BenchRead('PressureSP_x100',Working) or not SpPressureValid(Working) then Exit;
  if not BenchRead('StationMode',Mode) then Exit;
  if not ((Mode=0) or (Mode=10) or (Mode=11) or (Mode=12) or
          (Mode=20) or (Mode=21) or (Mode=22)) then Exit;
  if not BenchRead('SpFeedbackVersion',Version) or (Version<>1) then Exit;
  if not BenchRead('SpConfirmedDrive',WordValue) then Exit;
  if not BenchRead('SpConfirmed_x100',WordValue) then Exit;
  if not BenchRead('SpApplyPhase',WordValue) then Exit;
  if not BenchRead('SpApplyError',WordValue) then Exit;
  if not BenchRead('SpApplyDetail',WordValue) then Exit;
  if not BenchRead('SpApplyFlags',WordValue) or ((WordValue and 3)=3) then Exit;
  if not BenchRead('RemotePhase',WordValue) or (WordValue=1) then Exit;
  if BenchRemoteDraftCode<>0 then Exit;
  try
    Command:=GetVariableByAddress('Стенд.Device1.PressureSP_Command');
    if Command=nil then Exit;
    if not Command.Outer then Exit;
    if Command.Address<>'Стенд.Device1.PressureSP_Command' then Exit;
    if LowerCase(Command.OPCServerName)<>LowerCase(ProcessOPCServer) then Exit;
    if LowerCase(Command.ComputerName)<>LowerCase(ProcessOPCHost) then Exit;
    if not Command.IsGoodQuality then Exit;
    if (Command.DecimalOffset<>0) or (Command.DecimalMultiplier<>1.0) then Exit;
    if Command.OriginalAsInt<>Working then Exit;
    Result:=True;
  except
    Command:=nil;
  end;
end;

function BenchSpCurrent(Working, Mode: Int64): Boolean;
begin
  Result:=(BenchSpOwner<>'') and (Working=BenchSpBase) and (Mode=BenchSpMode)
    and (SpControlSeconds>=BenchSpAt) and (SpControlSeconds-BenchSpAt<=30.0);
end;

procedure BenchSpObserve;
var Command: TM_Variable; Working, Mode: Int64;
begin
  if BenchSpOwner='' then begin BenchCancelDraft; Exit; end;
  if not BenchSpGate(Command,Working,Mode) or not BenchSpCurrent(Working,Mode) then
  begin
    BenchCancelDraft;
    BenchSpNote.Text:='Черновик сброшен. Сверьте режим, связь и уставку.';
  end;
end;

procedure BenchAdjust(Delta: Integer; const Client, UserLabel: string; UserID: Int64);
var Command: TM_Variable; Working, Mode, Candidate: Int64; Why: string;
begin
  if not SpControlActor(Client,UserID,Why) then begin BenchRemoteTell(Client,Why); Exit; end;
  if (BenchSpOwner<>'') and ((BenchSpOwner<>Client) or (BenchSpUser<>UserID)) then
  begin BenchRemoteTell(Client,'Черновик у другого оператора'); Exit; end;
  if Delta=0 then
  begin BenchCancelDraft; BenchSpNote.Text:='Черновик отменён'; Exit; end;
  if not ((Delta=10) or (Delta=-10) or (Delta=1)) then Exit;
  if not BenchSpGate(Command,Working,Mode) then
  begin
    BenchCancelDraft;
    BenchSpNote.Text:='Запись недоступна. Сверьте связь, режим и обратную связь ПЛК.';
    Exit;
  end;
  if (BenchSpOwner<>'') and not BenchSpCurrent(Working,Mode) then
  begin
    BenchCancelDraft;
    BenchSpNote.Text:='Условия изменились. Задайте значение заново.';
    Exit;
  end;
  if Delta=1 then
  begin
    if (BenchSpOwner<>Client) or (BenchSpUser<>UserID) or (BenchSpOwner='') then Exit;
    Candidate:=BenchSpTarget;
    BenchCancelDraft;
    if not SpPressureValid(Candidate) or (Candidate=Working) then Exit;
    try
      BenchRemoteLog(UserLabel+' / уставка '+FormatFloat('0.0',Candidate/100.0)+' бар');
      Command.Value:=Integer(Candidate);
      BenchSpNote.Text:='Отправлено '+FormatFloat('0.0',Candidate/100.0)+' бар. Сверьте уставку ПЛК.';
    except
      BenchSpNote.Text:='Результат неизвестен. Сверьте уставку ПЛК.';
    end;
    Exit;
  end;
  if BenchSpOwner='' then Candidate:=Working+Delta else Candidate:=BenchSpTarget+Delta;
  if not SpPressureValid(Candidate) then
  begin BenchRemoteTell(Client,'Диапазон 0,1–11,9 бар'); Exit; end;
  BenchSpBase:=Working; BenchSpMode:=Mode; BenchSpTarget:=Candidate;
  BenchSpOwner:=Client; BenchSpUser:=UserID; BenchSpAt:=SpControlSeconds;
  BenchSpDraft.Text:=FormatFloat('0.0',Candidate/100.0);
  BenchSpApply.Enabled:=Candidate<>Working;
  BenchSpNote.Text:='Черновик для стенда. Проверьте значение перед применением.';
end;
