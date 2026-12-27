{ Same seven bit conditions as the saved station message catalogue.
  A communication alarm is not a drive fault code or a cascade exclusion. }
function PairDriveAlarm(Lo: Int64; N: Integer): string;
begin
  Result:='';
  if (Lo<0) or (N<2) or (N>4) then Exit;
  if (Lo and (1 shl (8+N)))<>0 then Result:='Нет связи или ожидание опроса'
  else if (Lo and (1 shl (4+N)))<>0 then Result:='Нет готовности';
end;

function PairMaskText(Lo, Hi: Int64): string;
var N: Integer; Reason: string;
begin
  Result:='';
  for N:=2 to 4 do begin
    Reason:=PairDriveAlarm(Lo,N);
    if (Result='') and (Reason<>'') then Result:='ПЧ'+IntToStr(N)+' · '+Reason;
  end;
  if ((Lo and 8)<>0) and (Result='') then Result:='Давление недостоверно';
  if Result='' then Result:='Аварии ПЛК'
  else if ((Lo and (Lo-1))<>0) or (Hi<>0) then Result:=Result+' и др.';
  Result:=Result+' · маски '+IntToStr(Lo)+' / '+IntToStr(Hi);
end;

procedure PairPump(Site, N: Integer; Live, CurrentGood, FaultGood: Boolean;
  Mode, Leader, Mask, AlarmLow: Int64; var Summary: string; var Missing, Faulted: Boolean);
var Num, Prefix, RoleText, MemberText, StateText, Hz, Amps, Hours, Fault, Setting, Description: string;
    Member, Q, F, A, Minutes, Code, Native, Target: Int64;
    Ink, MemberInk, CodeInk, Run, Index: Integer;
    SpeedGood, HasFault, Manual: Boolean;
    RoleLabel, MemberLabel, StateLabel, HzLabel, AmpLabel, HoursLabel, CodeLabel, Bar,
    TitleLabel, SummaryHz, StartBtn, StopBtn: TM_Text;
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
  PairLabel(HzLabel,Hz,Ink); PairLabel(SummaryHz,Hz,Ink);
  PairLabel(AmpLabel,Amps,PairText); PairLabel(HoursLabel,Hours,PairText);
  PairLabel(CodeLabel,Fault,CodeInk);
  Summary:=Summary+'      ПЧ '+Num+'   '+Hz;
  Setting:='—';
  if Manual and PairTarget(Site,N,Target) then Setting:=PairValue(N,Target);
  PairField(Site,N,EditField,Buffer,Manual,Setting);
  StartBtn.Visible:=Manual; StopBtn.Visible:=Manual;
end;
