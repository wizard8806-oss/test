var
  RemoteDraftClient, RemoteActorLabel: string;
  RemoteDraftUser, RemoteDraftCode, RemoteBaseTicket, RemoteLocalTicket: Int64;
  RemoteLastTicket, RemoteLastPhase, RemoteLastReason, RemoteActorTicket: Int64;
  RemoteDraftAt: Double;
  RemoteHadLink: Boolean;
  RemoteAlivePrimed, RemoteAliveMoving: Boolean;
  RemoteAlivePrevious: Int64;
  RemoteAliveTick, RemoteAliveProgress: Double;

function RemoteCodeValid(Code: Int64): Boolean;
begin
  Result := (Code=1) or (Code=2) or ((Code>=11) and (Code<=14))
    or ((Code>=21) and (Code<=24));
end;

function RemoteActionText(Code: Int64): string;
begin
  if Code=1 then Result:='Пуск станции AUTO'
  else if Code=2 then Result:='Стоп станции AUTO'
  else if (Code>=11) and (Code<=14) then
    Result:='Пуск ПЧ '+IntToStr(Code-10)+' MANUAL'
  else if (Code>=21) and (Code<=24) then
    Result:='Стоп ПЧ '+IntToStr(Code-20)+' MANUAL'
  else Result:='Выберите действие';
end;

procedure RemoteSetConfirmEnabled(Value: Boolean);
begin
  if RemoteConfirmButton.Enabled<>Value then RemoteConfirmButton.Enabled:=Value;
end;

procedure RemoteForget;
begin
  RemoteSetConfirmEnabled(False);
  RemoteDraftClient:=''; RemoteDraftUser:=-1;
  RemoteDraftCode:=0; RemoteBaseTicket:=0; RemoteLocalTicket:=0;
end;

procedure OshRemoteClientConnected;
begin
  RemoteForget;
end;

procedure RemoteTell(const Client, Text: string);
begin
  if Client<>'' then ShowMessageClient(Client,'Ошский. Пуск / Стоп',Text);
end;

procedure RemoteLog(const Text: string);
begin
  AddMessage(Now,mkMessage,'Ошский. Управление. '+Text,False,False);
end;

function RemoteServiceFresh(Heart: Int64; SecondsNow: Double): Boolean;
var Delta: Int64;
begin
  Result:=False;
  if RemoteAlivePrimed and ((SecondsNow<RemoteAliveTick)
    or (SecondsNow-RemoteAliveTick>10.0)) then
  begin RemoteAlivePrimed:=False; RemoteAliveMoving:=False; end;
  RemoteAliveTick:=SecondsNow;
  if not RemoteAlivePrimed then
  begin
    RemoteAlivePrimed:=True; RemoteAliveMoving:=False;
    RemoteAlivePrevious:=Heart; RemoteAliveProgress:=SecondsNow; Exit;
  end;
  if Heart<>RemoteAlivePrevious then
  begin
    Delta:=Heart-RemoteAlivePrevious;
    if Delta<0 then Delta:=Delta+65536;
    RemoteAlivePrevious:=Heart; RemoteAliveProgress:=SecondsNow;
    RemoteAliveMoving:=(Delta<=60);
  end;
  if SecondsNow-RemoteAliveProgress>=15.0 then RemoteAliveMoving:=False;
  Result:=RemoteAliveMoving;
end;

function RemoteLive(var Phase, Code, Ticket, Reason, Source: Int64): Boolean;
var WordValue, Heart, Again: Int64; Route, Age: Integer;
begin
  Result:=False;
  if not ProcessWord('MapVersion',WordValue) or (WordValue<>32) then Exit;
  if not ProcessWord('PlcSchemaVersion',WordValue) or (WordValue<>27110) then Exit;
  if not ProcessWord('PlcAliveCounter',Heart) then Exit;
  RouteFreshStep(True,Heart,SpControlSeconds,Route,Age);
  if Route<>1 then Exit;
  if not ProcessWord('RemoteVersion',WordValue) or (WordValue<>27432) then
    begin RemoteAlivePrimed:=False; RemoteAliveMoving:=False; Exit; end;
  if not ProcessWord('RemoteAliveCounter',WordValue) then
    begin RemoteAlivePrimed:=False; RemoteAliveMoving:=False; Exit; end;
  if not RemoteServiceFresh(WordValue,SpControlSeconds) then Exit;
  if not ProcessWord('RemoteTicket',Ticket) then Exit;
  if not ProcessWord('RemotePhase',Phase) then Exit;
  if not ProcessWord('RemoteAction',Code) then Exit;
  if not ProcessWord('RemoteReason',Reason) then Exit;
  if not ProcessWord('RemoteSource',Source) then Exit;
  if not ProcessWord('RemoteTicket',Again) or (Again<>Ticket) then Exit;
  if not ProcessWord('RemotePhase',Again) or (Again<>Phase) then Exit;
  Result:=True;
end;

function RemoteModeMatches(Code: Int64): Boolean;
var Mode: Int64;
begin
  Result:=False;
  if not ProcessWord('StationMode',Mode) then Exit;
  if (Code=1) or (Code=2) then
    Result:=(Mode=10) or (Mode=11) or (Mode=12)
  else if RemoteCodeValid(Code) then
    Result:=(Mode=20) or (Mode=21) or (Mode=22);
end;

function RemoteWrite(const Item: string; Value: Int64): Boolean;
var V: TM_Variable;
begin
  Result:=False;
  if (Item<>'RemotePrepare') and (Item<>'RemoteConfirm') then Exit;
  V:=GetVariableByAddress(ProcessItemPrefix+Item);
  if V=nil then Exit;
  if not V.Outer then Exit;
  if V.Address<>ProcessItemPrefix+Item then Exit;
  if LowerCase(V.OPCServerName)<>LowerCase(ProcessOPCServer) then Exit;
  if LowerCase(V.ComputerName)<>LowerCase(ProcessOPCHost) then Exit;
  if not V.IsGoodQuality then Exit;
  if (V.DecimalOffset<>0) or (V.DecimalMultiplier<>1.0) then Exit;
  V.Value:=Integer(Value);
  Result:=True;
end;

procedure OshRemotePrepare(Action: Integer; const Client, UserLabel: string; UserID: Int64);
var Phase, Code, Ticket, Reason, Source: Int64; Why: string; PriorityStop: Boolean;
begin
  if not RemoteCodeValid(Action) then Exit;
  if not SpControlActor(Client,UserID,Why) then begin RemoteTell(Client,Why); Exit; end;
  if not RemoteLive(Phase,Code,Ticket,Reason,Source) then
    begin RemoteForget; RemoteTell(Client,'Нет свежего совместимого ответа ПЛК'); Exit; end;
  if not RemoteModeMatches(Action) then
    begin RemoteTell(Client,'Физический режим не разрешает выбранное действие'); Exit; end;
  PriorityStop:=(Phase=1) and ((Code=1) or ((Code>=11) and (Code<=14)))
    and ((Action=2) or (Action=Code+10));
  if (Phase=1) and not PriorityStop then
    begin RemoteTell(Client,'Ожидается подтверждение другой заявки'); Exit; end;
  if (RemoteDraftCode<>0) and not PriorityStop then
    begin RemoteTell(Client,'Ожидается ответ на предыдущий выбор'); Exit; end;
  RemoteHadLink:=True;
  RemoteDraftClient:=Client; RemoteDraftUser:=UserID; RemoteDraftCode:=Action;
  RemoteBaseTicket:=Ticket; RemoteLocalTicket:=0; RemoteDraftAt:=SpControlSeconds;
  RemoteSetConfirmEnabled(False);
  try
    RemoteLog('SCADA / '+UserLabel+' / '+RemoteActionText(Action)+' / выбор');
    if not RemoteWrite('RemotePrepare',Action) then
      begin RemoteForget; RemoteTell(Client,'Тег выбора команды недоступен'); end;
  except RemoteForget; RemoteTell(Client,'Результат выбора неизвестен. Сверьте ответ ПЛК'); end;
end;

function RemotePendingReply(Phase, Code, Ticket, Source: Int64): Boolean;
begin
  Result:=(RemoteDraftClient<>'') and (RemoteDraftUser>=0)
    and RemoteCodeValid(RemoteDraftCode) and (RemoteDraftCode=Code)
    and (Phase=1) and (Source=2) and (Ticket<>0) and (Ticket<>RemoteBaseTicket)
    and (SpControlSeconds>=RemoteDraftAt) and (SpControlSeconds-RemoteDraftAt<=30.0);
end;

procedure RemoteCaptureTicket(Phase, Code, Ticket, Source: Int64);
begin
  if (RemoteLocalTicket=0) and RemotePendingReply(Phase,Code,Ticket,Source) then
    RemoteLocalTicket:=Ticket;
end;

function RemoteConfirmationReady(Phase, Code, Ticket, Source: Int64): Boolean;
begin
  Result:=False;
  if not RemotePendingReply(Phase,Code,Ticket,Source) then Exit;
  if (RemoteLocalTicket=0) or (RemoteLocalTicket<>Ticket) then Exit;
  Result:=RemoteModeMatches(Code);
end;

procedure OshRemoteConfirm(const Client, UserLabel: string; UserID: Int64);
var Phase, Code, Ticket, Reason, Source: Int64; Why: string;
begin
  if not SpControlActor(Client,UserID,Why) then begin RemoteTell(Client,Why); Exit; end;
  if not RemoteLive(Phase,Code,Ticket,Reason,Source) then
    begin RemoteForget; RemoteTell(Client,'Нет свежего ответа ПЛК'); Exit; end;
  if (RemoteDraftClient=Client) and (RemoteDraftUser=UserID) then
    RemoteCaptureTicket(Phase,Code,Ticket,Source);
  if (RemoteDraftClient<>Client) or (RemoteDraftUser<>UserID) or (RemoteDraftCode<>Code)
    or (RemoteLocalTicket=0) or (RemoteLocalTicket<>Ticket) or (Source<>2) or (Phase<>1) then
    begin RemoteTell(Client,'У этого сеанса нет ожидающего подтверждения'); Exit; end;
  if (SpControlSeconds<RemoteDraftAt) or (SpControlSeconds-RemoteDraftAt>30.0)
    or not RemoteModeMatches(Code) then
    begin RemoteForget; RemoteTell(Client,'Условия заявки изменились. Выберите действие заново'); Exit; end;
  RemoteActorLabel:=UserLabel; RemoteActorTicket:=Ticket;
  RemoteForget;
  try
    RemoteLog('SCADA / '+UserLabel+' / '+RemoteActionText(Code)+' / подтверждение '+IntToStr(Ticket));
    if not RemoteWrite('RemoteConfirm',Ticket) then RemoteTell(Client,'Тег подтверждения недоступен');
  except RemoteTell(Client,'Доставка неизвестна. Сверьте ответ ПЛК'); end;
end;

function RemoteOutcome(Phase, Reason: Int64): string;
begin
  case Phase of
    0: Result:='Выберите действие';
    1: Result:='Ожидается подтверждение оператора';
    5: Result:='Заявка принята ПЛК. Фактический RUN показан в карточках';
    6: case Reason of
      1: Result:='Отказ. Неверная команда или исчерпан номер';
      2: Result:='Изменился физический режим';
      3: Result:='Не выполнены разрешения и защиты';
      4: Result:='Истекло время подтверждения';
      5: Result:='Пуск отменён после нового адресного сброса';
      else Result:='Отказ ПЛК '+IntToStr(Reason);
    end;
    else Result:='Неизвестная фаза '+IntToStr(Phase);
  end;
end;

procedure OshRemoteObserve;
var Phase, Code, Ticket, Reason, Source: Int64; Summary, Actor: string;
begin
  if not RemoteLive(Phase,Code,Ticket,Reason,Source) then
  begin
    RemoteForget; RemoteHadLink:=False;
    RemoteStatus.Text:='Пуск / Стоп недоступен. Нет свежего контракта ПЛК 27432';
    Exit;
  end;
  if not RemoteHadLink then RemoteForget;
  RemoteHadLink:=True;
  if (RemoteDraftCode<>0) and ((SpControlSeconds<RemoteDraftAt)
    or (SpControlSeconds-RemoteDraftAt>30.0)) then RemoteForget;
  RemoteCaptureTicket(Phase,Code,Ticket,Source);
  if (RemoteLocalTicket<>0) and ((Ticket<>RemoteLocalTicket) or (Phase<>1)) then RemoteForget;
  RemoteSetConfirmEnabled(RemoteConfirmationReady(Phase,Code,Ticket,Source));
  Summary:=RemoteActionText(Code)+' / '+RemoteOutcome(Phase,Reason);
  if Ticket<>0 then Summary:=Summary+' / №'+IntToStr(Ticket);
  RemoteStatus.Text:=Summary;
  if (RemoteDraftCode<>0) and (RemoteLocalTicket=0) then
    RemoteStatus.Text:=RemoteActionText(RemoteDraftCode)+' / Ожидается номер новой заявки от ПЛК';
  if (Phase>0) and ((Ticket<>RemoteLastTicket) or (Phase<>RemoteLastPhase)
    or (Reason<>RemoteLastReason)) then
  begin
    Actor:='SCADA';
    if (Ticket=RemoteActorTicket) and (RemoteActorLabel<>'') then Actor:=Actor+' / '+RemoteActorLabel;
    RemoteLog(Actor+' / '+Summary);
  end;
  RemoteLastTicket:=Ticket; RemoteLastPhase:=Phase; RemoteLastReason:=Reason;
end;
