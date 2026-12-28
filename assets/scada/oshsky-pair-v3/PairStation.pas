procedure PairStation(Site: Integer);
var Live, CurrentGood, FaultGood, Missing, Faulted, Auto, GoodMask, GoodAlarms: Boolean;
    Mode, Leader, Mask, V, Pressure, Src, ClockValue, Lo, Hi, Interval, Elapsed, Phase: Int64;
    Count, N, K, LinkInk, AlarmInk, ModeInk: Integer;
    Link, Caption, PV, SP, Follow, Run, Counter, Summary, AlarmText, Rotation, Recent, LastGap, Spread: string;
    ModeLabel, LinkLabel, AlarmLabel, PVLabel, SPLabel, FollowLabel, RunLabel, CountLabel,
    RotationLabel, SpreadLabel, BreakLabel, SPEditLabel, FollowEditLabel,
    OverviewBreak, OverviewPrior, OverviewPlot, OverviewMode, OverviewLink, OverviewAlarm, OverviewPV, OverviewSP,
    OverviewFollow, OverviewRun, OverviewCount, OverviewLast, ChartLink, ChartValues,
    AlarmLink, AlarmStatus, AutoStart, AutoStop, AutoMode, AutoState, First, Second, Third, FirstA, SecondA, ThirdA: TM_Text;
    SPField, FollowField: TM_Field; SPBuffer, FollowBuffer: TM_Variable;
begin
  case Site of
__STATION_OBJECTS__
    else Exit;
  end;
  Live:=PairLive(Site);
  ClockValue:=-1;
  CurrentGood:=(PairSteps[Site]>0) and PairIs(Site,'CurrentExportVersion',27401) and PairWord(Site,'CurrentExportHeartbeat',ClockValue);
  CurrentGood:=PairProgress(Site+2,CurrentGood,ClockValue,SpControlSeconds) and Live;
  ClockValue:=-1;
  FaultGood:=(PairSteps[Site]>0) and PairIs(Site,'FaultExportVersion',27428) and PairWord(Site,'FaultExportHeartbeat',ClockValue);
  FaultGood:=PairProgress(Site+4,FaultGood,ClockValue,SpControlSeconds) and Live;
  PV:='—'; SP:='—'; Follow:='—'; Run:='—'; Counter:='—'; Mode:=-1; Mask:=-1; Leader:=-1;
  LinkInk:=PairAmber; Link:='Нет свежих данных ПЛК'; ModeInk:=PairGrey;
  Caption:='Режим неизвестен'; Rotation:='—'; GoodMask:=False; GoodAlarms:=False;
  Lo:=-1; Hi:=-1; Pressure:=-1; Spread:='';
  if Live then
  begin
    Link:='ПЛК на связи'; LinkInk:=PairGreen; Counter:=IntToStr(PairLast[Site]);
    Spread:=PairSpread(Site);
    if PairWord(Site,'StationMode',Mode) then
    begin
      case PairMode(Mode) of
        0: Caption:='Режим не выбран';
        1: begin Caption:='Автоматический'; ModeInk:=PairTeal; end;
        2: begin Caption:='Ручной'; ModeInk:=PairPurple; end;
        3: begin Caption:='Ошибка селектора'; ModeInk:=PairRed; end;
      end;
    end;
    if PairIs(Site,'PressureSourceOK',1) and PairWord(Site,'PressureSource',Src)
      and (Src>=1) and (Src<=4) and PairWord(Site,'PressurePV_x100',V) and (V<=1600)
      then begin Pressure:=V; PV:=FormatFloat('0.00',V/100.0); end;
    if PairTarget(Site,0,V) then SP:=PairValue(0,V);
    if PairTarget(Site,5,V) then Follow:=PairValue(5,V);
    GoodMask:=PairWord(Site,'PumpRunOutputMask',Mask) and (Mask<=15);
    if GoodMask then begin
      Count:=0;
      for N:=0 to 3 do if (Mask and (1 shl N))<>0 then Count:=Count+1;
      Run:=IntToStr(Count)+' / 4';
    end;
    if not PairWord(Site,'LeaderPump',Leader) then Leader:=-1;
    if PairWord(Site,'RotationIntervalMinutes',Interval) and (Interval>0)
      and PairWord(Site,'RotationElapsedMinutes',Elapsed) and PairWord(Site,'RotationPhase',Phase) then
    begin
      Rotation:='Ротация   '+FormatFloat('0.0',Elapsed/60.0)+' из '+FormatFloat('0.0',Interval/60.0)+' ч';
      if Phase=11 then Rotation:=Rotation+'  ·  Ожидание резерва'
      else Rotation:=Rotation+'  ·  фаза '+IntToStr(Phase);
    end;
    GoodAlarms:=PairWord(Site,'AlarmLo',Lo);
    { R2551 bits 8..15 belong to CL50 generation and mute. }
    if PairWord(Site,'AlarmHi',Hi) then Hi:=Hi and 255 else GoodAlarms:=False;
  end
  else begin
    if PairSteps[Site]>0 then Link:='Ожидание движения счётчика';
  end;
  PairLinkText(Site,Live,Link,LastGap);
  PairLabel(BreakLabel,LastGap,PairAmber); PairLabel(OverviewBreak,LastGap,PairAmber);
  PairLabel(SpreadLabel,Spread,PairTeal);
  PairPlot(Site,Pressure,OverviewPlot);
  PairChange(Site,13,PairMode(Mode),Caption,ModeInk,PairMode(Mode)=3);
  Auto:=Live and (PairMode(Mode)=1);
  PairLabel(ModeLabel,Caption,ModeInk); PairLabel(OverviewMode,Caption,ModeInk);
  PairLabel(LinkLabel,Link,LinkInk); PairLabel(OverviewLink,Link,LinkInk);
  PairLabel(ChartLink,Link,LinkInk); PairLabel(AlarmLink,Link,LinkInk);
  PVLabel.Text:=PV; SPLabel.Text:=SP; FollowLabel.Text:=Follow; RunLabel.Text:=Run; CountLabel.Text:=Counter;
  if PV='—' then PairLabel(OverviewPV,'Нет данных',PairGrey) else PairLabel(OverviewPV,PV,PairBlue);
  OverviewSP.Text:=SP; OverviewFollow.Text:=Follow;
  SPEditLabel.Visible:=Auto; FollowEditLabel.Visible:=Auto;
  OverviewRun.Text:=Run; OverviewCount.Text:=Counter;
  RotationLabel.Text:=Rotation;
  PairObserveSetting(Site,Live,Mode);
  PairField(Site,0,SPField,SPBuffer,Auto,SP); PairField(Site,5,FollowField,FollowBuffer,Auto,Follow);
  PairLabel(AutoMode,Caption,ModeInk); PairLabel(AutoState,Link,LinkInk);
  AutoStart.Visible:=Auto; AutoStop.Visible:=Auto;
  Summary:='Давление   '+PV+' бар      Уставка   '+SP+' бар     ·     Гц';
  { One confirmed alarm is sufficient to warn, but clearing requires both words. }
  Missing:=not GoodAlarms; Faulted:=(Lo>0) or (Hi>0);
  for N:=1 to 4 do PairPump(Site,N,Live,CurrentGood,FaultGood,Mode,Leader,Mask,Lo,Summary,Missing,Faulted);
  ChartValues.Text:=Summary;
  V:=-1;
  if GoodAlarms then V:=Lo+Hi*65536;
  if V>0 then Recent:=PairReason(Lo,Hi)
  else Recent:='Аварии ПЛК · маски сброшены';
  if V>0 then AlarmInk:=PairRed else AlarmInk:=PairGrey;
  PairChange(Site,14,V,Recent,AlarmInk,V>0);
  AlarmText:='Аварии неизвестны'; AlarmInk:=PairAmber;
  if Live then begin
    if Faulted or (PairMode(Mode)=3) then begin AlarmText:='Есть авария'; AlarmInk:=PairRed; end
    else if Missing or (PairMode(Mode)<0) then AlarmText:='Аварии · неполные данные'
    else begin AlarmText:='Аварий нет'; AlarmInk:=PairGreen; end;
  end;
  PairLabel(AlarmLabel,AlarmText,AlarmInk);
  if V>0 then PairLabel(AlarmStatus,PairMaskText(Lo,Hi),AlarmInk)
  else PairLabel(AlarmStatus,AlarmText,AlarmInk);
  if V>0 then PairLabel(OverviewAlarm,Recent,AlarmInk)
  else PairLabel(OverviewAlarm,AlarmText,AlarmInk);
  K:=3*Site;
  PairLabel(First,PairRow[K],PairInk[K]); PairLabel(FirstA,PairRow[K],PairInk[K]);
  PairLabel(Second,PairRow[K+1],PairInk[K+1]); PairLabel(SecondA,PairRow[K+1],PairInk[K+1]);
  PairLabel(Third,PairRow[K+2],PairInk[K+2]); PairLabel(ThirdA,PairRow[K+2],PairInk[K+2]);
  Recent:=PairRow[K];
  if Recent='' then Recent:='Нет событий с начала наблюдения';
  if PairRow[K]='' then PairLabel(OverviewLast,Recent,PairGrey)
  else PairLabel(OverviewLast,Recent,PairInk[K]);
  PairLabel(OverviewPrior,PairRow[K+1],PairInk[K+1]);
  PairRibbon(Site,Live,Mode);
end;

procedure PairTick;
var K: Integer;
begin
  PairTeal:=RGB(96,224,198); PairGrey:=RGB(175,194,211); PairPurple:=RGB(176,180,255);
  PairGreen:=RGB(125,226,177); PairRed:=RGB(255,140,134); PairAmber:=RGB(255,208,128);
  PairBlue:=RGB(117,205,255); PairText:=RGB(238,245,252);
  PairStation(0); PairStation(1);
  K:=0;
  if PairSteps[0]>=2 then K:=K+1;
  if PairSteps[1]=3 then K:=K+1;
  if K=2 then PairLabel(P3OLinks,'Обе станции на связи',PairGreen)
  else PairLabel(P3OLinks,'Станций на связи    '+IntToStr(K)+' из 2',PairAmber);
end;
