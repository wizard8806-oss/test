{ PLC 95.A010..017 and 95.W010..017 export readiness and link independently. }
function PairDriveAlarm(Lo: Int64; N: Integer): string;
begin
  Result:='';
  if (Lo<0) or (N<1) or (N>4) then Exit;
  if (Lo and (1 shl (8+N)))<>0 then Result:='Нет связи или ожидание опроса'
  else if (Lo and (1 shl (4+N)))<>0 then Result:='Нет готовности';
end;

function PairDriveList(Lo, Offset: Int64): string;
var N: Integer;
begin
  Result:='';
  for N:=1 to 4 do if (Lo and (1 shl (Integer(Offset)+N)))<>0 then begin
    if Result<>'' then Result:=Result+',';
    Result:=Result+IntToStr(N);
  end;
  if Result='1,2,3,4' then Result:='1–4';
  if Result='2,3,4' then Result:='2–4';
end;

function PairReason(Lo, Hi: Int64): string;
var Drives: string;
begin
  Result:='';
  Drives:=PairDriveList(Lo,8);
  if Drives<>'' then Result:='ПЧ'+Drives+' · Нет связи или ожидание опроса';
  Drives:=PairDriveList(Lo,4);
  if Drives<>'' then begin
    if Result<>'' then Result:=Result+' · ';
    Result:=Result+'ПЧ'+Drives+' · Нет готовности';
  end;
  if (Lo and 8)<>0 then begin
    if Result<>'' then Result:=Result+' · ';
    Result:=Result+'Давление недостоверно';
  end;
  if ((Lo and 57367)<>0) or (Hi<>0) then begin
    if Result<>'' then Result:=Result+' · ';
    Result:=Result+'Аварии ПЛК';
  end;
end;

function PairMaskText(Lo, Hi: Int64): string;
begin
  Result:=PairReason(Lo,Hi)+' · маски '+IntToStr(Lo)+' / '+IntToStr(Hi);
end;

procedure PairPump(Site, N: Integer; Live, CurrentGood, FaultGood: Boolean;
  Mode, Leader, Mask, AlarmLow: Int64; var Summary: string; var Missing, Faulted: Boolean);
var Num, Prefix, RoleText, MemberText, StateText, Hz, Amps, Hours, Fault, Setting, Description: string;
    Member, Q, F, A, Minutes, Code, Native, Target: Int64;
    Ink, MemberInk, CodeInk, Run, Index, Tint: Integer;
    SpeedGood, HasFault, Manual: Boolean;
    RoleLabel, MemberLabel, StateLabel, HzLabel, AmpLabel, HoursLabel, CodeLabel, Bar,
    TitleLabel, SummaryHz, SummaryState, SummaryTitle, StartBtn, StopBtn: TM_Text;
    EditField: TM_Field; Buffer: TM_Variable;
begin
  Index:=Site*4+N;
  case Index of
__PUMP_OBJECTS__
    else Exit;
  end;
  Num:=IntToStr(N); Prefix:='Vfd'+Num;
  Manual:=Live and (PairMode(Mode)=2);
  MemberText:='Участие в каскаде неизвестно'; MemberInk:=PairGrey;
  RoleText:='—'; Member:=-1;
  if Live and PairWord(Site,'Pump'+Num+'AutoMember',Member) then
  begin
    if Member=0 then begin MemberText:='Исключён из каскада'; MemberInk:=PairPurple; end
    else if Member=1 then begin MemberText:='В каскаде'; MemberInk:=PairTeal; end
    else Member:=-1;
  end;
  if not Live then Member:=-1;
  PairChange(Site,4+N,Member,'Насос '+Num+' · '+MemberText,MemberInk,False);
  Run:=-1;
  if Live and (Mask>=0) and (Mask<=15) then
  begin
    if (Mask and (1 shl (N-1)))<>0 then Run:=1 else Run:=0;
  end;
  if Manual then RoleText:='Ручной'
  else if (PairMode(Mode)=1) and (Member=1) and (Leader>=1) and (Leader<=4) then
  begin
    if N=Leader then RoleText:='Ведущий'
    else if Run=1 then RoleText:='Ведомый' else RoleText:='Резерв';
  end;
  if Run=1 then Description:='Команда RUN выдана' else Description:='Нет команды RUN';
  PairChange(Site,8+N,Run,'Насос '+Num+' · '+Description,PairBlue,False);
  Hours:='—'; Hz:='—'; Amps:='—'; Fault:='—'; CodeInk:=PairGrey;
  if Live and PairRead(Site,'Pump'+Num+'RunMinutes',Minutes) then
    Hours:=FormatFloat('0.0',Minutes/60.0);
  SpeedGood:=Live and PairWord(Site,Prefix+'FreqState',Q) and PairWord(Site,Prefix+'FreqRaw',F)
    and (((Q=1) and (F=0)) or ((Q=2) and (F>0) and (F<=5990)));
  if SpeedGood then Hz:=FormatFloat('0.0',F/10.0);
  if SpeedGood and CurrentGood and PairWord(Site,Prefix+'CurrentSnapshotRaw',A) then
    Amps:=FormatFloat('0.0',A/10.0);
  HasFault:=False;
  if FaultGood and PairFaultCode(Site,Prefix+'Fault',Code) then
  begin
    HasFault:=Code>0; Fault:=IntToStr(Code);
    if HasFault then begin Faulted:=True; CodeInk:=PairRed; end;
  end
  else begin Missing:=True; Code:=-1; end;
  PairChange(Site,N,Code,'ПЧ '+Num+' · подтверждён код '+Fault,CodeInk,HasFault);
  Ink:=PairGrey; StateText:='Нет данных ПЛК';
  if Live then begin
    StateText:='Нет данных ПЧ'; Ink:=PairAmber;
    if HasFault then begin StateText:='Авария ПЧ · код '+Fault; Ink:=PairRed; end
    else if PairDriveAlarm(AlarmLow,N)<>'' then
    begin StateText:=PairDriveAlarm(AlarmLow,N); Ink:=PairRed; end
    else if SpeedGood then
    begin
      if Run<0 then StateText:='Команда RUN неизвестна'
      else if (Run=1) and (F=0) then StateText:='RUN выдан · 0 Гц'
      else if (Run=0) and (F>0) then StateText:='Частота без команды RUN'
      else if not PairWord(Site,Prefix+'NativeState',Native) or (Native<1) or (Native>3) or (Code<0) then
        StateText:='Статус ПЧ не подтверждён'
      else if (F=0) and (Native=3) then begin StateText:='Остановлен'; Ink:=PairGrey; end
      else if (F>0) and (Native<>3) then begin StateText:='Работает · RUN'; Ink:=PairTeal; end
      else StateText:='Проверьте состояние ПЧ';
    end;
  end;
  PairLabel(RoleLabel,RoleText,PairGrey);
  PairLabel(MemberLabel,MemberText,MemberInk);
  PairLabel(StateLabel,StateText,Ink);
  PairLabel(TitleLabel,'Насос '+Num,Ink);
  if Bar.Color<>Ink then Bar.Color:=Ink;
  PairLabel(HzLabel,Hz,Ink);
  Tint:=RGB(31,51,69);
  if Ink=PairAmber then Tint:=RGB(62,49,32)
  else if Ink=PairRed then Tint:=RGB(67,39,48)
  else if Ink=PairTeal then Tint:=RGB(19,57,57);
  if SummaryState.Color<>Tint then SummaryState.Color:=Tint;
  if SummaryHz.Color<>Tint then SummaryHz.Color:=Tint;
  if SummaryTitle.Color<>Tint then SummaryTitle.Color:=Tint;
  if not SpeedGood then Hz:='Нет данных' else Hz:=Hz+' Гц';
  PairLabel(SummaryHz,Hz,Ink);
  if StateText='Нет связи или ожидание опроса' then StateText:='Связь / опрос ПЧ'
  else if StateText='Статус ПЧ не подтверждён' then StateText:='Статус неизвестен'
  else if StateText='Проверьте состояние ПЧ' then StateText:='Проверить ПЧ'
  else if StateText='Частота без команды RUN' then StateText:='Частота без RUN'
  else if StateText='Команда RUN неизвестна' then StateText:='RUN неизвестен'
  else if HasFault then StateText:='Код ПЧ '+Fault;
  PairLabel(SummaryState,StateText,Ink);
  PairLabel(AmpLabel,Amps,PairText); PairLabel(HoursLabel,Hours,PairText);
  PairLabel(CodeLabel,Fault,CodeInk);
  Summary:=Summary+'      ПЧ '+Num+'   '+HzLabel.Text;
  Setting:='—';
  if Manual and PairTarget(Site,N,Target) then Setting:=PairValue(N,Target);
  PairField(Site,N,EditField,Buffer,Manual,Setting);
  StartBtn.Visible:=Manual; StopBtn.Visible:=Manual;
end;
