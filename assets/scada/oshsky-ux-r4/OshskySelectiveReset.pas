var
  ResetDraftClient, ResetActorLabel: string;
  ResetDraftUser, ResetDraftDrive, ResetBaseTicket, ResetLocalTicket: Int64;
  ResetLastTicket, ResetLastPhase, ResetLastReason: Int64;
  ResetActorTicket: Int64;
  ResetDraftTime: Double;
  ResetHadLink: Boolean;

function ResetLive(var Phase, Source, Drive, Ticket, Prior, Reason: Int64): Boolean;
var Map, Contract, Marker, Heart, Again: Int64; Route, Age: Integer;
begin
  Result := False;
  if not ProcessWord('MapVersion',Map) or (Map<>32) then Exit;
  if not ProcessWord('PlcSchemaVersion',Contract) or (Contract<>27110) then Exit;
  if not ProcessWord('PlcAliveCounter',Heart) then Exit;
  RouteFreshStep(True,Heart,SpControlSeconds,Route,Age);
  if Route<>1 then Exit;
  if not ProcessWord('ResetVersion',Marker) or (Marker<>27429) then Exit;
  if not ProcessWord('ResetTicket',Ticket) then Exit;
  if not ProcessWord('ResetPhase',Phase) then Exit;
  if not ProcessWord('ResetSource',Source) then Exit;
  if not ProcessWord('ResetDrive',Drive) then Exit;
  if not ProcessWord('ResetInitialFault',Prior) then Exit;
  if not ProcessWord('ResetReason',Reason) then Exit;
  if not ProcessWord('ResetTicket',Again) or (Again<>Ticket) then Exit;
  if not ProcessWord('ResetPhase',Again) or (Again<>Phase) then Exit;
  Result := True;
end;

function ResetOwnFault(Drive: Integer; var Code: Int64): Boolean;
var Name: string; Quality, Seq, After, Contract, Held: Int64;
begin
  Result:=False;
  if (Drive<1) or (Drive>4) then Exit;
  if not ProcessWord('FaultExportVersion',Contract) or (Contract<>27428) then Exit;
  Name:='Vfd'+IntToStr(Drive)+'Fault';
  if not ProcessWord(Name+'Sequence',Seq) or (Seq=0) then Exit;
  if not ProcessWord(Name+'OwnFresh',Quality) or (Quality<>1) then Exit;
  if not ProcessWord(Name+'Confirmed',Code) then Exit;
  if Code=0 then
    if not ProcessWord('ResetInhibit'+IntToStr(Drive),Held) or (Held<>1) then Exit;
  if not ProcessWord(Name+'OwnFresh',Quality) or (Quality<>1) then Exit;
  Result:=ProcessWord(Name+'Sequence',After) and (After=Seq);
end;

function ResetOutcome(Phase, Reason: Int64): string;
begin
  case Phase of
    0: Result:='Выберите аварийный ПЧ';
    1: Result:='Ожидается подтверждение оператора';
    2: Result:='Ожидается канал ПЧ';
    3: Result:='Команда отправлена';
    4,8: Result:='Проверяется новая собственная выборка ПЧ';
    5: Result:='Сброс подтверждён. Насос возвращён в обычную очередь';
    9: Result:='Свежий код 0. Доставка прежнего сброса не подтверждена. Насос в очереди';
    6: case Reason of
      2: Result:='Отказ. Проверьте адрес, контракт ПЛК и ресурс номера запроса';
      4: Result:='Истекло время подтверждения';
      5: Result:='Состояние выбранного ПЧ изменилось';
      6: Result:='Канал ПЧ занят. Сброс не отправлен';
      7: Result:='Доставка не подтверждена ответом выбранного ПЧ';
      8: Result:='Вышло время ответа ПЧ';
      9: Result:='Ответ получен. Авария сохранилась';
      10: Result:='Нет новой собственной выборки после ответа';
      11: Result:='Потеряна связь с выбранным ПЧ';
      12: Result:='Нет подтверждённой свежей аварии';
      13: Result:='Выбранный ПЧ работает или сохраняется RUN';
      else Result:='Отказ ПЛК, причина '+IntToStr(Reason);
    end;
    else Result:='Неизвестная фаза '+IntToStr(Phase);
  end;
end;

procedure ResetForget;
begin
  ResetDraftClient:=''; ResetDraftUser:=-1;
  ResetDraftDrive:=0; ResetLocalTicket:=0; ResetBaseTicket:=0;
end;

procedure ResetLog(const Text: string);
begin
  AddMessage(Now,mkMessage,'Ошский. Адресный сброс. '+Text,False,False);
end;

procedure ResetTell(const Client, MessageText: string);
begin
  if Client<>'' then ShowMessageClient(Client,'Адресный сброс ПЧ',MessageText);
end;

function ResetWrite(const Item: string; Value: Int64): Boolean;
var V: TM_Variable;
begin
  Result:=False;
  if (Item<>'ResetScadaPrepare') and (Item<>'ResetScadaConfirm') then Exit;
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

procedure OshResetPrepare(Pump: Integer; const Client, UserLabel: string; UserID: Int64);
var Phase, Source, Drive, Ticket, Prior, Reason, Code: Int64; Why: string;
begin
  if not SpControlActor(Client,UserID,Why) then begin ResetTell(Client,Why); Exit; end;
  if not ResetLive(Phase,Source,Drive,Ticket,Prior,Reason) then
    begin ResetTell(Client,'Нет свежих данных ПЛК'); Exit; end;
  if (Phase<>0) and (Phase<>5) and (Phase<>6) and (Phase<>9) then
    begin ResetTell(Client,'Уже есть операция для ПЧ '+IntToStr(Drive)); Exit; end;
  if (ResetDraftDrive<>0) then begin ResetTell(Client,'Ожидается ответ на предыдущий выбор'); Exit; end;
  if not ResetOwnFault(Pump,Code) then begin ResetTell(Client,'У выбранного ПЧ нет свежей подтверждённой аварии'); Exit; end;
  ResetDraftClient:=Client; ResetDraftUser:=UserID; ResetDraftTime:=SpControlSeconds;
  ResetBaseTicket:=Ticket; ResetLocalTicket:=0; ResetDraftDrive:=Pump;
  try
    ResetLog('SCADA / '+UserLabel+' / ПЧ '+IntToStr(Pump)+' / запрос, исходный код '+IntToStr(Code));
    if not ResetWrite('ResetScadaPrepare',Pump) then
      begin ResetForget; ResetTell(Client,'Тег выбора ПЧ недоступен'); end;
  except ResetForget; ResetTell(Client,'Результат запроса неизвестен. Сверьте состояние ПЛК'); end;
end;

procedure OshResetConfirm(const Client, UserLabel: string; UserID: Int64);
var Phase, Source, Drive, Ticket, Prior, Reason, Code: Int64; Why: string;
begin
  if not SpControlActor(Client,UserID,Why) then begin ResetTell(Client,Why); Exit; end;
  if not ResetLive(Phase,Source,Drive,Ticket,Prior,Reason) then
    begin ResetForget; ResetTell(Client,'Нет свежего ответа ПЛК'); Exit; end;
  if (ResetDraftDrive=0) or (ResetDraftClient<>Client) or (ResetDraftUser<>UserID)
     or (ResetLocalTicket=0) or (Ticket<>ResetLocalTicket) or (Drive<>ResetDraftDrive)
     or (Source<>2) or (Phase<>1) then
    begin ResetTell(Client,'У этого оператора нет ожидающего подтверждения'); Exit; end;
  if not ResetOwnFault(Integer(Drive),Code) or (Code<>Prior) then
    begin ResetForget; ResetTell(Client,'Состояние ПЧ изменилось'); Exit; end;
  ResetActorLabel:=UserLabel;
  ResetActorTicket:=Ticket;
  ResetForget;
  try
    ResetLog('SCADA / '+UserLabel+' / ПЧ '+IntToStr(Drive)+' / подтверждён оператором запрос '+IntToStr(Ticket));
    if not ResetWrite('ResetScadaConfirm',Ticket) then ResetTell(Client,'Тег подтверждения недоступен');
  except ResetTell(Client,'Доставка неизвестна. Сверьте ответ ПЛК'); end;
end;

procedure OshResetObserve;
var Phase, Source, Drive, Ticket, Prior, Reason: Int64; Who, Summary: string;
begin
  if not ResetLive(Phase,Source,Drive,Ticket,Prior,Reason) then
  begin ResetForget; ResetHadLink:=False; R3ResetStatus.Text:='Адресный сброс. Нет свежей связи с ПЛК'; Exit; end;
  if not ResetHadLink then ResetForget;
  ResetHadLink:=True;
  if (ResetDraftDrive>0) and ((SpControlSeconds<ResetDraftTime) or (SpControlSeconds-ResetDraftTime>30.0)) then ResetForget;
  if (ResetDraftDrive>0) and (Source=2) and (Drive=ResetDraftDrive)
     and (Ticket<>0) and (Ticket<>ResetBaseTicket) and (Phase=1) then ResetLocalTicket:=Ticket;
  if (ResetDraftDrive>0) and (((Source<>2) and (Phase>0) and (Phase<5))
     or ((Phase=6) and (Source=2) and (Drive=ResetDraftDrive) and (Ticket<>ResetBaseTicket))
     or ((ResetLocalTicket<>0) and ((Phase<>1) or (Ticket<>ResetLocalTicket)))) then ResetForget;
  if Source=1 then Who:='панель' else if Source=2 then Who:='SCADA' else Who:='';
  Summary:=ResetOutcome(Phase,Reason);
  if (Phase=1) and (Prior=0) then Summary:='Подтвердите сверку состояния. Записи в ПЧ не будет';
  if (Drive>=1) and (Drive<=4) then
    Summary:='ПЧ '+IntToStr(Drive)+' / '+Who+' / '+Summary+' / исходный код '+IntToStr(Prior);
  R3ResetStatus.Text:=Summary;
  if (Phase>0) and ((Ticket<>ResetLastTicket) or (Phase<>ResetLastPhase) or (Reason<>ResetLastReason)) then
  begin
    if (Source=2) and (Ticket=ResetActorTicket) and (ResetActorLabel<>'') then Who:=Who+' / '+ResetActorLabel;
    ResetLog(Who+' / запрос '+IntToStr(Ticket)+' / '+Summary);
  end;
  ResetLastTicket:=Ticket; ResetLastPhase:=Phase; ResetLastReason:=Reason;
end;
