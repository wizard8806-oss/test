function PairParse(Slot: Integer; const Input: string; var Raw: Int64): Boolean;
var S: string; I, Whole, Fraction: Integer; Point: Boolean;
begin
  Result:=False; S:=Trim(Input); Point:=False;
  Whole:=0; Fraction:=0; Raw:=0;
  if (Slot<0) or (Slot>5) or (Length(S)<1) or (Length(S)>8) then Exit;
  for I:=1 to Length(S) do
  begin
    if (S[I]=',') or (S[I]='.') then
    begin
      if Point or (Whole=0) or (I=Length(S)) then Exit;
      Point:=True;
    end
    else begin
      if (S[I]<'0') or (S[I]>'9') then Exit;
      if Point then Fraction:=Fraction+1 else Whole:=Whole+1;
      if (Fraction>1) and (S[I]<>'0') then Exit;
      if Fraction<=1 then Raw:=Raw*10+StrToInt(Copy(S,I,1));
    end;
  end;
  if Fraction=0 then Raw:=Raw*10;
  if Slot=0 then begin Raw:=Raw*10; Result:=Raw<=1190; end
  else Result:=PairHzRange(Slot,Raw);
end;

function PairOwn(Site: Integer; const Client: string; UserID: Int64): Boolean;
begin
  Result:=(PairOwner[Site]<>'') and (PairOwner[Site]=Client) and (PairUser[Site]=UserID);
end;

function PairRemoteOwn(Site: Integer): Boolean;
begin
  if Site=0 then Result:=(RemoteDraftCode=PairAction[Site]) and PairOwn(Site,RemoteDraftClient,RemoteDraftUser)
    and (PairAt[Site]=RemoteDraftAt)
  else Result:=(BenchRemoteDraftCode=PairAction[Site]) and PairOwn(Site,BenchRemoteDraftClient,BenchRemoteDraftUser)
    and (PairAt[Site]=BenchRemoteDraftAt);
end;

function PairReady(Site: Integer): Boolean;
begin
  if Site=0 then Result:=RemoteConfirmButton.Enabled else Result:=BenchRemoteConfirmButton.Enabled;
end;

procedure PairClear(Site: Integer; const Reason: string);
begin
  if (PairAction[Site]>0) and PairRemoteOwn(Site) then begin
    if Site=0 then RemoteForget else BenchRemoteForget;
  end;
  PairOwner[Site]:=''; PairAction[Site]:=0;
  PairNote[Site]:=Reason; PairNoteAt[Site]:=SpControlSeconds; PairShow[Site]:=0;
end;

procedure PairConnect;
var I: Integer;
begin
  PairClear(0,''); PairClear(1,'');
  for I:=0 to 11 do PairDisplayed[I]:='';
end;

function PairStill(Site: Integer; Mode: Int64): Boolean;
begin
  Result:=False;
  if (PairOwner[Site]='') or (Mode<>PairSelectedMode[Site]) then Exit;
  if (SpControlSeconds<PairAt[Site]) or (SpControlSeconds-PairAt[Site]>=30.0) then Exit;
  Result:=(PairAction[Site]>0) and PairRemoteOwn(Site);
end;

function PairInputBusy(Site: Integer): Boolean;
begin
  Result:=PairWaiting[Site] or (PairOwner[Site]<>'');
  if Site=0 then Result:=Result or SpControlPending or SpDraftActive or (RemoteDraftCode<>0)
  else Result:=Result or (BenchSpOwner<>'') or (BenchRemoteDraftCode<>0);
end;

function PairHzAvailable(Site: Integer): Boolean;
begin
  Result:=PairIs(Site,'ManualOutputsVersion',27110) and PairIs(Site,'ManualCodeVersion',27110);
end;

function PairHzGate(Site, Slot: Integer; Mode: Int64): Boolean;
var Phase, Code, Ticket, Reason, Source: Int64;
begin
  Result:=False;
  if (Slot<1) or (Slot>5) or PairInputBusy(Site) then Exit;
  if Slot=5 then begin if PairMode(Mode)<>1 then Exit; end
  else if PairMode(Mode)<>2 then Exit;
  if not PairHzAvailable(Site) or not PairIs(Site,'StationMode',Mode) then Exit;
  if Site=0 then begin
    if not RemoteLive(Phase,Code,Ticket,Reason,Source) then Exit;
  end
  else begin
    if not BenchRemoteLive(Phase,Code,Ticket,Reason,Source) then Exit;
  end;
  Result:=(Phase=0) or (Phase=5) or (Phase=6);
end;

function PairSettingTitle(Slot: Integer): string;
begin
  if Slot=0 then Result:='Уставка АВТО'
  else if Slot=5 then Result:='Ведомые' else Result:='Задание ПЧ '+IntToStr(Slot);
end;

{ No delayed write. Keep only the value to compare with a later PLC sample.
  Kut pressure already has its own feedback in StationSpApply. }
procedure PairAwaitReading(Site, Slot: Integer; Mode, Target: Int64);
begin
  PairWaitSlot[Site]:=Slot; PairWaitMode[Site]:=Mode; PairWaitTarget[Site]:=Target;
  PairWaitHeart[Site]:=PairLast[Site]; PairWaitAt[Site]:=SpControlSeconds;
  PairWaiting[Site]:=True;
end;

procedure PairObserveSetting(Site: Integer; Live: Boolean; Mode: Int64);
var Slot: Integer; Readback: Int64; Elapsed: Double; Note, UnitText: string;
begin
  if not PairWaiting[Site] then Exit;
  Slot:=PairWaitSlot[Site];
  Elapsed:=SpControlSeconds-PairWaitAt[Site];
  Note:=PairSettingTitle(Slot)+' · результат неизвестен. Проверьте задание на панели.';
  if Live and (Mode=PairWaitMode[Site]) and (Elapsed>=0.0) and (Elapsed<15.0)
    and ((Slot=0) or PairHzAvailable(Site)) and PairTarget(Site,Slot,Readback) then
  begin
    if (PairLast[Site]=PairWaitHeart[Site]) or (Readback<>PairWaitTarget[Site]) then Exit;
    UnitText:=' Гц'; if Slot=0 then UnitText:=' бар';
    Note:=PairSettingTitle(Slot)+' · прочитано задание '+PairValue(Slot,Readback)+UnitText;
  end;
  PairWaiting[Site]:=False; PairWaitSlot[Site]:=0;
  if (PairOwner[Site]='') and (PairShow[Site]<>2) then begin
    PairClear(Site,Note); PairSelectedMode[Site]:=Mode;
  end;
  PairEvent(Site,PairBlue,Note,False);
end;

procedure PairSendHz(Site, Slot: Integer; Mode, Base, Target: Int64; const UserLabel: string);
var Command: TM_Variable; Note: string;
begin
  if not PairHzRange(Slot,Target) or (Base=Target) or not PairHzGate(Site,Slot,Mode) then
  begin PairClear(Site,'Задание отменено. Проверьте режим, версии и незавершённые команды.'); Exit; end;
  try
    if not PairItem(Site,PairHzTag(Slot),Command) or (Command.OriginalAsInt<>Base) then
    begin PairClear(Site,'Изменилось задание или качество связи. Повторите ввод.'); Exit; end;
    Note:=PairName(Site)+' · '+PairSettingTitle(Slot)+'   '+PairValue(Slot,Base)+' → '+PairValue(Slot,Target)+' Гц';
    AddMessageToGroup(Now,mkMessage,PairGroup(Site),Note+' · запрос · '+UserLabel,False,False);
    PairClear(Site,Note+' · ожидается чтение задания.');
    PairAwaitReading(Site,Slot,Mode,Target);
    Command.Value:=Integer(Target);
  except
    PairWaiting[Site]:=False; PairWaitSlot[Site]:=0;
    PairClear(Site,'Результат неизвестен. Проверьте задание на панели.');
  end;
end;

procedure PairSendPressure(Site: Integer; Mode, Base, Target: Int64;
  const Client, UserLabel: string; UserID: Int64);
var Command: TM_Variable; Working, CheckMode: Int64;
begin
  if not SpPressureValid(Target) then begin
    PairClear(Site,'Запись от 0,1 бар по правилам проекта. Уставка не изменена.'); Exit;
  end;
  if (Base=Target) or PairInputBusy(Site) or (PairMode(Mode)<>1)
    or not PairIs(Site,'StationMode',Mode) then Exit;
  PairClear(Site,'');
  if Site=0 then begin
    PairDirectDraft(Integer(Target),Client,UserLabel,UserID);
    if not SpControlOwnDraft(Client,UserID) then begin PairShow[Site]:=1; Exit; end;
    if (SpDraftRaw<>Target) or (SpDraftBase<>Base) then begin
      SpControlClearDraft; PairClear(Site,'Уставка изменилась. Повторите ввод.'); Exit;
    end;
    StationSpApply(Client,UserLabel,UserID);
    if SpControlOwnDraft(Client,UserID) then SpControlClearDraft;
  end
  else begin
    if not BenchSpGate(Command,Working,CheckMode) or (Working<>Base) or (CheckMode<>Mode) then begin
      PairClear(Site,'Стенд · проверьте режим и обратную связь ПЛК.'); Exit;
    end;
    BenchSpBase:=Working; BenchSpMode:=Mode; BenchSpTarget:=Target;
    BenchSpOwner:=Client; BenchSpUser:=UserID; BenchSpAt:=SpControlSeconds;
    PairAwaitReading(Site,0,Mode,Target);
    BenchAdjust(1,Client,UserLabel,UserID);
    if (BenchSpOwner=Client) and (BenchSpUser=UserID) then BenchCancelDraft;
  end;
  PairShow[Site]:=1;
end;

procedure PairField(Site, Slot: Integer; Field: TM_Field; Buffer: TM_Variable;
  Allowed: Boolean; const Actual: string);
var Index: Integer;
begin
  Index:=Site*6+Slot; PairDisplayed[Index]:='';
  Field.Visible:=Allowed and not Buffer.Outer;
  if not Field.Visible then Exit;
  Field.Enabled:=(Actual<>'—') and not PairInputBusy(Site)
    and ((Slot=0) or PairHzAvailable(Site));
  if Buffer.Archiving then Buffer.Archiving:=False;
  if Buffer.AsStr<>Actual then Buffer.Value:=Actual;
  if Field.Enabled then PairDisplayed[Index]:=Actual;
end;

procedure PairRibbon(Site: Integer; Live: Boolean; Mode: Int64);
var Accept, Cancel, Info, AutoAccept, AutoCancel, AutoInfo: TM_Text;
    LabelText, Status: string; Ink: Integer; Pending, Ready, AutoSelection: Boolean;
begin
  if Site=0 then begin Accept:=P30Accept; Cancel:=P30Cancel; Info:=P30Info; end
  else begin Accept:=P31Accept; Cancel:=P31Cancel; Info:=P31Info; end;
  if Site=0 then begin
    AutoAccept:=P3RChoice03; AutoCancel:=P3RChoice04; AutoInfo:=P3RResult0; Status:=RemoteStatus.Text;
  end
  else begin
    AutoAccept:=P3RChoice13; AutoCancel:=P3RChoice14; AutoInfo:=P3RResult1; Status:=BenchRemoteStatus.Text;
  end;
  Pending:=PairOwner[Site]<>'';
  if not Pending and ((PairSelectedMode[Site]<>Mode) or (SpControlSeconds<PairNoteAt[Site])
    or (SpControlSeconds-PairNoteAt[Site]>30.0)) then begin
    PairShow[Site]:=0; PairNote[Site]:='';
  end;
  if not Pending then PairSelectedMode[Site]:=Mode;
  if Pending and (not Live or not PairStill(Site,Mode)) then
  begin
    PairClear(Site,'Выбор отменён. Проверьте режим, связь и задание.');
    Pending:=False;
  end;
  Ready:=False; Ink:=PairGrey;
  LabelText:=PairNote[Site];
  if not Live then begin LabelText:='Нет свежих данных ПЛК. Управление недоступно.'; Ink:=PairAmber; end
  else if Pending then
  begin
    Ink:=PairBlue;
    Ready:=PairReady(Site);
    if not Ready then begin LabelText:=LabelText+' · ожидание ответа ПЛК'; Ink:=PairAmber; end;
  end
  else if PairShow[Site]=1 then begin
    if Site=0 then LabelText:=ProcessMainScope.Text else LabelText:=BenchSpNote.Text;
  end
  else if PairShow[Site]=2 then begin
    if Site=0 then LabelText:=RemoteStatus.Text else LabelText:=BenchRemoteStatus.Text;
  end
  else if LabelText='' then begin
    if (PairMode(Mode)>0) and (PairMode(Mode)<3) and not PairHzAvailable(Site) then
      LabelText:='Частоты доступны для просмотра. Проверьте версии ПЛК и профиль OPC.'
    else if PairMode(Mode)=1 then LabelText:='Уставка и частота ведомых · введите число и нажмите Enter для отправки.'
    else if PairMode(Mode)=2 then LabelText:='Задание в Гц · отправка по Enter. Пуск и стоп подтвердите после ответа ПЛК.'
    else LabelText:='Проверьте положение переключателя на шкафу.';
  end;
  AutoSelection:=Pending and ((PairAction[Site]=1) or (PairAction[Site]=2));
  if not Live then Status:='Нет свежих данных ПЛК'
  else if PairMode(Mode)<>1 then Status:='Для команд станции нужен режим АВТО на шкафу.'
  else if AutoSelection then Status:=LabelText
  else if Pending then Status:='На странице станции ожидается подтверждение команды.'
  else if PairShow[Site]<>2 then Status:='Выберите пуск или останов станции.';
  if AutoSelection then PairLabel(AutoInfo,Status,Ink) else PairLabel(AutoInfo,Status,PairGrey);
  AutoAccept.Visible:=AutoSelection and Ready; AutoAccept.Enabled:=AutoAccept.Visible;
  AutoCancel.Visible:=AutoSelection;
  if AutoSelection then LabelText:=LabelText+' · вкладка «Пуск / Стоп»';
  Accept.Enabled:=Ready and not AutoSelection; Accept.Visible:=Accept.Enabled;
  Cancel.Visible:=Pending and not AutoSelection; PairLabel(Info,LabelText,Ink);
end;

procedure PairEdit(Site, Slot: Integer; const Input, Client, UserLabel: string; UserID: Int64);
var Mode, Base, Wanted: Int64; Why: string; Need: Integer;
begin
  if (Site<0) or (Site>1) or (Slot<0) or (Slot>5) then Exit;
  if not SpControlActor(Client,UserID,Why) or PairInputBusy(Site) then Exit;
  if not PairLive(Site) or not PairWord(Site,'StationMode',Mode) then Exit;
  Need:=2; if (Slot=0) or (Slot=5) then Need:=1;
  if (PairMode(Mode)<>Need) or (Mode<>PairSelectedMode[Site]) or not PairTarget(Site,Slot,Base)
    or (PairDisplayed[Site*6+Slot]<>PairValue(Slot,Base)) then
    PairClear(Site,'Условия изменились. Сверьте режим и текущее задание.')
  else if not PairParse(Slot,Input,Wanted) then begin
    Why:='от 10 до 50 Гц'; if Slot=5 then Why:='от 20 до 50 Гц';
    if Slot=0 then Why:='от 0 до 11,9 бар';
    PairClear(Site,'Проверьте ввод. '+PairSettingTitle(Slot)+' · '+Why+' с шагом 0,1.');
  end
  else if Base=Wanted then PairClear(Site,'Задание совпадает с текущим значением.')
  else if Slot=0 then PairSendPressure(Site,Mode,Base,Wanted,Client,UserLabel,UserID)
  else PairSendHz(Site,Slot,Mode,Base,Wanted,UserLabel);
  PairRibbon(Site,True,Mode);
end;

procedure PairChoose(Site, Action: Integer; const Client, UserLabel: string; UserID: Int64);
var Mode, Setting: Int64; Why, Title: string; Need, Pump: Integer; Stop: Boolean; Before: Double;
begin
  if (Site<0) or (Site>1) or not RemoteCodeValid(Action) then Exit;
  if not SpControlActor(Client,UserID,Why) then Exit;
  if not PairLive(Site) or not PairWord(Site,'StationMode',Mode) then Exit;
  Need:=2; if Action<=2 then Need:=1;
  if PairMode(Mode)<>Need then Exit;
  Stop:=(Action=2) or (Action>=21);
  if not Stop and (PairWaiting[Site] or ((Site=0) and SpControlPending)) then begin
    ShowMessageClient(Client,PairName(Site),'Дождитесь проверки задания.'); Exit;
  end;
  if not Stop and (PairOwner[Site]<>'') then begin
    ShowMessageClient(Client,PairName(Site),'Сначала отмените предыдущий выбор.'); Exit;
  end;
  if Stop then Title:='Стоп' else Title:='Пуск';
  if Need=1 then Title:=Title+' АВТО'
  else begin
    Pump:=Action mod 10;
    Title:=Title+' насоса '+IntToStr(Pump);
    if PairTarget(Site,Pump,Setting) then Title:=Title+' · задание '+PairValue(Pump,Setting)+' Гц'
    else Title:=Title+' · задание неизвестно';
  end;
  if Site=0 then begin
    Before:=RemoteDraftAt;
    OshRemotePrepare(Action,Client,UserLabel,UserID);
    if (RemoteDraftCode<>Action) or (RemoteDraftClient<>Client) or (RemoteDraftUser<>UserID)
      or (RemoteDraftAt=Before) then Exit;
    PairAt[Site]:=RemoteDraftAt;
  end
  else begin
    Before:=BenchRemoteDraftAt;
    BenchOshRemotePrepare(Action,Client,UserLabel,UserID);
    if (BenchRemoteDraftCode<>Action) or (BenchRemoteDraftClient<>Client) or (BenchRemoteDraftUser<>UserID)
      or (BenchRemoteDraftAt=Before) then Exit;
    PairAt[Site]:=BenchRemoteDraftAt;
  end;
  PairOwner[Site]:=Client; PairUser[Site]:=UserID; PairAction[Site]:=Action;
  PairSelectedMode[Site]:=Mode;
  PairNote[Site]:=PairName(Site)+' · '+Title;
  PairRibbon(Site,True,Mode);
end;

procedure PairFinish(Site: Integer; AutoPage: Boolean; Accept: Boolean; const Client, UserLabel: string; UserID: Int64);
var Mode: Int64; Why: string;
begin
  if (Site<0) or (Site>1) then Exit;
  if not SpControlActor(Client,UserID,Why) or not PairOwn(Site,Client,UserID) then Exit;
  if AutoPage<>((PairAction[Site]=1) or (PairAction[Site]=2)) then Exit;
  if not Accept then begin PairClear(Site,'Выбор отменён.'); Exit; end;
  if not PairLive(Site) or not PairWord(Site,'StationMode',Mode) or not PairStill(Site,Mode) then
  begin PairClear(Site,'Условия изменились. Повторите выбор.'); Exit; end;
  if not PairReady(Site) then Exit;
  if Site=0 then OshRemoteConfirm(Client,UserLabel,UserID)
  else BenchOshRemoteConfirm(Client,UserLabel,UserID);
  PairClear(Site,''); PairShow[Site]:=2;
  PairRibbon(Site,True,Mode);
end;

procedure PairDecide(Site: Integer; Accept: Boolean; const Client, UserLabel: string; UserID: Int64);
begin
  PairFinish(Site,False,Accept,Client,UserLabel,UserID);
end;

procedure PairAutoDecide(Site: Integer; Accept: Boolean; const Client, UserLabel: string; UserID: Int64);
begin
  PairFinish(Site,True,Accept,Client,UserLabel,UserID);
end;
