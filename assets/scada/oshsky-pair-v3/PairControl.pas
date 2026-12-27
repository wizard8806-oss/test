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
  PairOwner[Site]:=''; PairAction[Site]:=0; PairSlot[Site]:=-1;
  PairNote[Site]:=Reason; PairNoteAt[Site]:=SpControlSeconds; PairShow[Site]:=0;
end;

procedure PairConnect;
begin
  PairClear(0,''); PairClear(1,'');
end;

function PairStill(Site: Integer; Mode: Int64): Boolean;
var Value: Int64;
begin
  Result:=False;
  if (PairOwner[Site]='') or (Mode<>PairSelectedMode[Site]) then Exit;
  if (SpControlSeconds<PairAt[Site]) or (SpControlSeconds-PairAt[Site]>=30.0) then Exit;
  if PairAction[Site]>0 then Result:=PairRemoteOwn(Site)
  else Result:=PairTarget(Site,PairSlot[Site],Value) and (Value=PairBase[Site]);
end;

function PairHzAvailable(Site: Integer): Boolean;
begin
  Result:=PairIs(Site,'ManualOutputsVersion',27110) and PairIs(Site,'ManualCodeVersion',27110);
end;

function PairHzGate(Site, Slot: Integer; Mode: Int64): Boolean;
var Phase, Code, Ticket, Reason, Source: Int64;
begin
  Result:=False;
  if (Slot<1) or (Slot>5) or (PairWaitSlot[Site]<>0) then Exit;
  if Slot=5 then begin if PairMode(Mode)<>1 then Exit; end
  else if PairMode(Mode)<>2 then Exit;
  if not PairHzAvailable(Site) or not PairIs(Site,'StationMode',Mode) then Exit;
  if Site=0 then begin
    if (RemoteDraftCode<>0) or SpDraftActive or SpControlPending then Exit;
    if not RemoteLive(Phase,Code,Ticket,Reason,Source) then Exit;
  end
  else begin
    if (BenchRemoteDraftCode<>0) or (BenchSpOwner<>'') then Exit;
    if not BenchRemoteLive(Phase,Code,Ticket,Reason,Source) then Exit;
  end;
  Result:=(Phase=0) or (Phase=5) or (Phase=6);
end;

function PairHzTitle(Slot: Integer): string;
begin
  if Slot=5 then Result:='Ведомые' else Result:='Задание ПЧ '+IntToStr(Slot);
end;

procedure PairObserveHz(Site: Integer; Live: Boolean; Mode: Int64);
var Slot: Integer; Readback: Int64; Elapsed: Double; Note: string;
begin
  Slot:=PairWaitSlot[Site];
  if Slot=0 then Exit;
  Elapsed:=SpControlSeconds-PairWaitAt[Site];
  Note:=PairHzTitle(Slot)+' · результат неизвестен. Проверьте задание на панели.';
  if Live and (Mode=PairWaitMode[Site]) and (Elapsed>=0.0) and (Elapsed<15.0)
    and PairHzAvailable(Site) and PairTarget(Site,Slot,Readback) then
  begin
    if (PairLast[Site]=PairWaitHeart[Site]) or (Readback<>PairWaitTarget[Site]) then Exit;
    Note:=PairHzTitle(Slot)+' · прочитано задание '+PairValue(Slot,Readback)+' Гц';
  end;
  PairWaitSlot[Site]:=0;
  if PairOwner[Site]='' then begin
    PairNote[Site]:=Note; PairNoteAt[Site]:=SpControlSeconds; PairSelectedMode[Site]:=Mode;
  end;
  PairEvent(Site,PairBlue,Note,False);
end;

procedure PairSendHz(Site: Integer; Mode: Int64; const UserLabel: string);
var Command: TM_Variable; Slot: Integer; Base, Target: Int64; Note: string;
begin
  Slot:=PairSlot[Site]; Base:=PairBase[Site]; Target:=PairWanted[Site];
  if not PairHzRange(Slot,Target) or (Base=Target) or not PairHzGate(Site,Slot,Mode) then
  begin PairClear(Site,'Задание отменено. Проверьте режим, версии и незавершённые команды.'); Exit; end;
  try
    if not PairItem(Site,PairHzTag(Slot),Command) or (Command.OriginalAsInt<>Base) then
    begin PairClear(Site,'Изменилось задание или качество связи. Повторите ввод.'); Exit; end;
    Note:=PairNote[Site];
    AddMessageToGroup(Now,mkMessage,PairGroup(Site),Note+' · запрос · '+UserLabel,False,False);
    PairClear(Site,'Ожидается чтение задания. Повторной отправки не будет.');
    PairWaitSlot[Site]:=Slot; PairWaitMode[Site]:=Mode; PairWaitTarget[Site]:=Target;
    PairWaitHeart[Site]:=PairLast[Site]; PairWaitAt[Site]:=SpControlSeconds;
    Command.Value:=Integer(Target);
  except
    PairWaitSlot[Site]:=0;
    PairClear(Site,'Результат неизвестен. Проверьте задание на панели.');
  end;
end;

procedure PairField(Site, Slot: Integer; Field: TM_Field; Buffer: TM_Variable;
  Allowed: Boolean; const Actual: string);
var Display: string;
begin
  Field.Visible:=Allowed and not Buffer.Outer;
  if not Field.Visible then Exit;
  Field.Enabled:=(Actual<>'—') and (PairWaitSlot[Site]=0)
    and ((Slot=0) or PairHzAvailable(Site));
  if Buffer.Archiving then Buffer.Archiving:=False;
  Display:=Actual;
  if (PairOwner[Site]<>'') and (PairAction[Site]=0) and (Slot=PairSlot[Site]) then
    Display:=PairValue(Slot,PairWanted[Site]);
  if Buffer.AsStr<>Display then Buffer.Value:=Display;
end;

procedure PairRibbon(Site: Integer; Live: Boolean; Mode: Int64);
var Accept, Cancel, Info, AutoAccept, AutoCancel, AutoInfo: TM_Text;
    LabelText, Prompt, Status: string; Ink: Integer; Pending, Ready, AutoSelection: Boolean;
begin
  if Site=0 then begin Accept:=P30Accept; Cancel:=P30Cancel; Info:=P30Info; end
  else begin Accept:=P31Accept; Cancel:=P31Cancel; Info:=P31Info; end;
  if Site=0 then begin
    AutoAccept:=P3RChoice03; AutoCancel:=P3RChoice04; AutoInfo:=P3RResult0; Status:=RemoteStatus.Text;
  end
  else begin
    AutoAccept:=P3RChoice13; AutoCancel:=P3RChoice14; AutoInfo:=P3RResult1; Status:=BenchRemoteStatus.Text;
  end;
  PairObserveHz(Site,Live,Mode);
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
  Ready:=False; Prompt:='Задать'; Ink:=PairGrey;
  LabelText:=PairNote[Site];
  if not Live then begin LabelText:='Нет свежих данных ПЛК. Управление недоступно.'; Ink:=PairAmber; end
  else if Pending then
  begin
    Ink:=PairBlue;
    if PairAction[Site]<>0 then begin
      Prompt:='Подтвердить'; Ready:=PairReady(Site);
      if not Ready then begin LabelText:=LabelText+' · ожидание ответа ПЛК'; Ink:=PairAmber; end;
    end
    else if PairSlot[Site]<>0 then begin
      Ready:=PairHzGate(Site,PairSlot[Site],Mode);
      if not Ready then begin
        PairClear(Site,'Ввод отменён. Проверьте версии, режим и другие заявки.');
        Pending:=False; LabelText:=PairNote[Site]; Ink:=PairAmber;
      end;
    end
    else if not SpPressureValid(PairWanted[Site]) then begin
      LabelText:=LabelText+' · запись от 0,1 бар по правилам проекта'; Ink:=PairAmber;
    end
    else Ready:=True;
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
    else if PairMode(Mode)=1 then LabelText:='Уставка и частота ведомых · введите число, нажмите Enter и «Задать».'
    else if PairMode(Mode)=2 then LabelText:='Задание в Гц · Enter и «Задать». Пуск и стоп подтвердите после ответа ПЛК.'
    else LabelText:='Проверьте положение переключателя на шкафу.';
  end;
  AutoSelection:=Pending and ((PairAction[Site]=1) or (PairAction[Site]=2));
  if not Live then Status:='Нет свежих данных ПЛК'
  else if PairMode(Mode)<>1 then Status:='Для команд станции нужен режим АВТО на шкафу.'
  else if AutoSelection then Status:=LabelText
  else if Pending then Status:='На странице станции есть незавершённый ввод.'
  else if PairShow[Site]<>2 then Status:='Выберите пуск или останов станции.';
  if AutoSelection then PairLabel(AutoInfo,Status,Ink) else PairLabel(AutoInfo,Status,PairGrey);
  AutoAccept.Visible:=AutoSelection and Ready; AutoAccept.Enabled:=AutoAccept.Visible;
  AutoCancel.Visible:=AutoSelection;
  if AutoSelection then LabelText:=LabelText+' · вкладка «Пуск / Стоп»';
  Accept.Text:=Prompt; Accept.Enabled:=Ready and not AutoSelection; Accept.Visible:=Accept.Enabled;
  Cancel.Visible:=Pending and not AutoSelection; PairLabel(Info,LabelText,Ink);
end;

procedure PairEdit(Site, Slot: Integer; const Input, Client, UserLabel: string; UserID: Int64);
var Mode, Base, Wanted: Int64; Why, Title, UnitText: string; Need: Integer;
begin
  if (Site<0) or (Site>1) or (Slot<0) or (Slot>5) then Exit;
  if not SpControlActor(Client,UserID,Why) then Exit;
  if PairWaitSlot[Site]<>0 then Exit;
  if PairOwner[Site]<>'' then begin
    if not PairOwn(Site,Client,UserID) or (PairAction[Site]<>0) then Exit;
    PairClear(Site,'');
  end;
  if not PairLive(Site) or not PairWord(Site,'StationMode',Mode) then Exit;
  Need:=2; UnitText:=' Гц'; Title:='Задание ПЧ '+IntToStr(Slot);
  if Slot=0 then begin Need:=1; UnitText:=' бар'; Title:='Уставка АВТО'; end;
  if Slot=5 then begin Need:=1; Title:='Ведомые'; end;
  if (PairMode(Mode)<>Need) or not PairTarget(Site,Slot,Base) then Exit;
  if not PairParse(Slot,Input,Wanted) then begin
    Why:='10–50 Гц'; if Slot=5 then Why:='20–50 Гц';
    if Slot=0 then Why:='0–11,9 бар';
    PairClear(Site,'Проверьте ввод. '+Title+' · '+Why+' с шагом 0,1.');
  end
  else if Base=Wanted then PairClear(Site,'Задание совпадает с текущим значением.')
  else begin
    PairOwner[Site]:=Client; PairUser[Site]:=UserID; PairAt[Site]:=SpControlSeconds;
    PairAction[Site]:=0; PairSlot[Site]:=Slot; PairSelectedMode[Site]:=Mode;
    PairBase[Site]:=Base; PairWanted[Site]:=Wanted;
    PairNote[Site]:=PairName(Site)+' · '+Title+'   '+PairValue(Slot,Base)+' → '+PairValue(Slot,Wanted)+UnitText;
  end;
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
  if not Stop and (PairWaitSlot[Site]<>0) then begin
    ShowMessageClient(Client,PairName(Site),'Дождитесь чтения задания частоты.'); Exit;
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
  PairSelectedMode[Site]:=Mode; PairSlot[Site]:=-1;
  PairNote[Site]:=PairName(Site)+' · '+Title;
  PairRibbon(Site,True,Mode);
end;

procedure PairFinish(Site: Integer; AutoPage: Boolean; Accept: Boolean; const Client, UserLabel: string; UserID: Int64);
var Mode, Working, Target, CheckMode: Int64; Why: string; Command: TM_Variable;
begin
  if (Site<0) or (Site>1) then Exit;
  if not SpControlActor(Client,UserID,Why) or not PairOwn(Site,Client,UserID) then Exit;
  if AutoPage<>((PairAction[Site]=1) or (PairAction[Site]=2)) then Exit;
  if not Accept then begin PairClear(Site,'Выбор отменён.'); Exit; end;
  if not PairLive(Site) or not PairWord(Site,'StationMode',Mode) or not PairStill(Site,Mode) then
  begin PairClear(Site,'Условия изменились. Повторите выбор.'); Exit; end;
  if PairAction[Site]<>0 then begin
    if not PairReady(Site) then Exit;
    if Site=0 then OshRemoteConfirm(Client,UserLabel,UserID)
    else BenchOshRemoteConfirm(Client,UserLabel,UserID);
    PairClear(Site,''); PairShow[Site]:=2;
  end
  else if PairSlot[Site]>0 then PairSendHz(Site,Mode,UserLabel)
  else begin
    if (PairSlot[Site]<>0) or (PairMode(Mode)<>1) or (PairWaitSlot[Site]<>0) then Exit;
    Target:=PairWanted[Site];
    if not SpPressureValid(Target) then Exit;
    if Site=0 then begin
      if SpDraftActive or SpControlPending then Exit;
      PairDirectDraft(Integer(Target),Client,UserLabel,UserID);
      if not SpControlOwnDraft(Client,UserID) then Exit;
      if (SpDraftRaw<>Target) or (SpDraftBase<>PairBase[Site]) then begin
        SpControlClearDraft; PairClear(Site,'Уставка изменилась. Повторите ввод.'); Exit;
      end;
      PairClear(Site,'');
      StationSpApply(Client,UserLabel,UserID);
      if SpControlOwnDraft(Client,UserID) then SpControlClearDraft;
    end
    else begin
      if (BenchSpOwner<>'') or not BenchSpGate(Command,Working,CheckMode)
        or (Working<>PairBase[Site]) or (CheckMode<>Mode) then begin
        PairClear(Site,'Стенд · проверьте режим и обратную связь ПЛК.'); Exit;
      end;
      BenchSpBase:=Working; BenchSpMode:=Mode; BenchSpTarget:=Target;
      BenchSpOwner:=Client; BenchSpUser:=UserID; BenchSpAt:=SpControlSeconds;
      PairClear(Site,'');
      BenchAdjust(1,Client,UserLabel,UserID);
      if (BenchSpOwner=Client) and (BenchSpUser=UserID) then BenchCancelDraft;
    end;
    PairShow[Site]:=1;
  end;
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
