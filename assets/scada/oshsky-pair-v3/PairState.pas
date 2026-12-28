function PairName(Site: Integer): string;
begin
  if Site=0 then Result:='Кут «Ошский»' else Result:='Стенд';
end;

function PairGroup(Site: Integer): Integer;
begin
  if Site=0 then Result:=__KUT_GROUP__ else Result:=__BENCH_GROUP__;
end;

procedure PairJournal(Site: Integer; const Client: string);
begin
  if ((Site=0) or (Site=1)) and (Client<>'') then
    GoToMessagesGroupClient(Client,PairGroup(Site));
end;

procedure PairTrend(Site, Hours: Integer; const Client: string);
var G: TM_TrendGroup;
begin
  if (Client='') or (Site<0) or (Site>1) then Exit;
  if (Hours<>1) and (Hours<>6) and (Hours<>24) and (Hours<>48) then Exit;
  if Site=0 then G:=GetTrendGroupByName('UiTrend_station_001')
  else G:=GetTrendGroupByName('BenchPressureAndHz');
  if G<>nil then GoToTrendsGroupClient(Client,G.ID,Now-Hours/24.0,Now);
end;

function PairItem(Site: Integer; const Tag: string; var Item: TM_Variable): Boolean;
var Name: string;
begin
  Result:=False; Item:=nil;
  if Site=0 then Name:=ProcessItemPrefix+Tag
  else if Site=1 then Name:='Стенд.Device1.'+Tag
  else Exit;
  try
    Item:=GetVariableByAddress(Name);
    if Item=nil then Exit;
    if not Item.Outer or not Item.IsGoodQuality or (Item.Address<>Name) then Exit;
    if LowerCase(Item.ComputerName)<>LowerCase(ProcessOPCHost) then Exit;
    if LowerCase(Item.OPCServerName)<>LowerCase(ProcessOPCServer) then Exit;
    if (Item.DecimalOffset<>0) or (Item.DecimalMultiplier<>1.0) then Exit;
    Result:=True;
  except
    Item:=nil;
  end;
end;

function PairRead(Site: Integer; const Tag: string; var V: Int64): Boolean;
var Item: TM_Variable;
begin
  Result:=False; V:=-1;
  if not PairItem(Site,Tag,Item) then Exit;
  try
    V:=Item.OriginalAsInt;
    Result:=(V>=0) and (V<=4294967295);
  except
    V:=-1;
  end;
end;

function PairWord(Site: Integer; const Tag: string; var V: Int64): Boolean;
begin
  Result:=PairRead(Site,Tag,V) and (V<=65535);
  if not Result then V:=-1;
end;

function PairIs(Site: Integer; const Tag: string; Expected: Int64): Boolean;
var Value: Int64;
begin
  Result:=PairWord(Site,Tag,Value) and (Value=Expected);
end;

function PairProgress(K: Integer; Valid: Boolean; Value: Int64; Stamp: Double): Boolean;
var Diff: Int64;
begin
  Result:=False;
  if not Valid or (Value<0) or (Value>65535) then begin PairSteps[K]:=0; Exit; end;
  if (PairSteps[K]=0) or (Stamp<PairSampleAt[K]) or (Stamp-PairSampleAt[K]>10.0)
    or (Stamp-PairMoveAt[K]>=15.0) then
  begin
    PairSteps[K]:=1; PairMoveAt[K]:=Stamp;
  end
  else if Value<>PairLast[K] then
  begin
    Diff:=Value-PairLast[K];
    if Diff<0 then Diff:=Diff+65536;
    if Diff>60 then PairSteps[K]:=1
    else if PairSteps[K]<3 then PairSteps[K]:=PairSteps[K]+1;
    PairMoveAt[K]:=Stamp;
  end;
  PairLast[K]:=Value; PairSampleAt[K]:=Stamp;
  { The original Kut route resumes after one step. The bench needs two. }
  if K mod 2=0 then Result:=PairSteps[K]>=2 else Result:=PairSteps[K]=3;
end;

function PairLive(Site: Integer): Boolean;
var Counter: Int64; Good: Boolean;
begin
  Counter:=-1;
  Good:=PairIs(Site,'MapVersion',32) and PairIs(Site,'PlcSchemaVersion',27110)
    and PairWord(Site,'PlcAliveCounter',Counter);
  Result:=PairProgress(Site,Good,Counter,SpControlSeconds);
end;

function PairMode(Mode: Int64): Integer;
begin
  Result:=-1;
  case Mode of
    0: Result:=0;
    10,11,12: Result:=1;
    20,21,22: Result:=2;
    90: Result:=3;
  end;
end;

function PairHzTag(Slot: Integer): string;
begin
  Result:='';
  if Slot=5 then Result:='FollowersFrequencyRaw'
  else if (Slot>=1) and (Slot<=4) then Result:='Pump'+IntToStr(Slot)+'ManualFrequencyViewRaw';
end;

function PairHzRange(Slot: Integer; Raw: Int64): Boolean;
begin
  Result:=(Raw<=500) and (((Slot=5) and (Raw>=200))
    or ((Slot>=1) and (Slot<=4) and (Raw>=100)));
end;

function PairTarget(Site, Slot: Integer; var Raw: Int64): Boolean;
begin
  Result:=False; Raw:=-1;
  if Slot=0 then Result:=PairWord(Site,'PressureSP_x100',Raw) and (Raw<=1190) and (Raw mod 10=0)
  else if (Slot>=1) and (Slot<=5) then
    Result:=PairWord(Site,PairHzTag(Slot),Raw) and ((Raw=0) or PairHzRange(Slot,Raw));
end;

function PairValue(Slot: Integer; Raw: Int64): string;
begin
  if Slot=0 then Result:=FormatFloat('0.0',Raw/100.0)
  else Result:=FormatFloat('0.0',Raw/10.0);
end;

procedure PairEvent(Site, Ink: Integer; const Caption: string; Alarm: Boolean);
var J: Integer; Msg: string;
begin
  J:=Site*3;
  PairRow[J+2]:=PairRow[J+1]; PairRow[J+1]:=PairRow[J];
  PairInk[J+2]:=PairInk[J+1]; PairInk[J+1]:=PairInk[J];
  PairRow[J]:=TimeToStr(Now)+'    '+Caption; PairInk[J]:=Ink;
  Msg:=PairName(Site)+' · '+Caption;
  try
    if Alarm then AddMessageToGroup(Now,mkAlarm,PairGroup(Site),Msg,True,False)
    else AddMessageToGroup(Now,mkMessage,PairGroup(Site),Msg,False,False);
  except
    PairRow[J]:=PairRow[J]+' · ошибка записи в журнал'; PairInk[J]:=PairAmber;
  end;
end;

procedure PairChange(Site, Key: Integer; Value: Int64; const LabelText: string; Ink: Integer; Alarm: Boolean);
var I: Integer;
begin
  I:=Site*16+Key;
  if Value<0 then begin
    { Do not duplicate a continuing alarm when the link returns. }
    if (Key>4) and (Key<>14) then PairKnown[I]:=False;
    Exit;
  end;
  if PairKnown[I] then begin
    if PairBefore[I]<>Value then PairEvent(Site,Ink,LabelText,Alarm);
  end
  else if Alarm or (Key=0) then PairEvent(Site,Ink,LabelText,Alarm);
  PairBefore[I]:=Value; PairKnown[I]:=True;
end;

function PairFaultCode(Site: Integer; const Prefix: string; var Code: Int64): Boolean;
var Seq, Check: Int64;
begin
  Result:=PairWord(Site,Prefix+'Sequence',Seq) and (Seq>0)
    and PairIs(Site,Prefix+'OwnFresh',1)
    and PairWord(Site,Prefix+'Confirmed',Code)
    and PairIs(Site,Prefix+'OwnFresh',1)
    and PairWord(Site,Prefix+'Sequence',Check) and (Seq=Check);
end;

procedure PairLabel(Obj: TM_Text; const Caption: string; Ink: Integer);
begin
  if Obj.Text<>Caption then Obj.Text:=Caption;
  if Obj.FontColor<>Ink then Obj.FontColor:=Ink;
end;

function PairSecondsText(Span: Double): string;
begin
  if Span<0.0 then Result:='нет данных' else Result:=IntToStr(Trunc(Span+0.5))+' с';
end;

procedure PairLinkText(Site: Integer; Live: Boolean; var Link, LastGap: string);
var Stamp: Double; EventText: string; I: Integer;
begin
  Stamp:=SpControlSeconds; I:=Site*16;
  if (Stamp<PairBreakAt[Site]) or (Stamp<PairReadAt[Site]) then begin
    PairBreakAt[Site]:=0.0; PairReadAt[Site]:=0.0; PairLastBreak[Site]:='';
  end;
  if Live then begin
    PairReadAt[Site]:=PairMoveAt[Site];
    EventText:='ПЛК на связи';
    if PairBreakAt[Site]>0.0 then begin
      PairLastBreak[Site]:=PairSecondsText(Stamp-PairBreakAt[Site]);
      EventText:=EventText+' · Перерыв '+PairLastBreak[Site]; PairBreakAt[Site]:=0.0;
    end;
    PairChange(Site,0,1,EventText,PairGreen,False);
    Link:='ПЛК на связи · '+PairSecondsText(Stamp-PairReadAt[Site])+' назад';
  end
  else if PairKnown[I] then begin
    if PairBefore[I]=1 then PairBreakAt[Site]:=Stamp;
    PairChange(Site,0,0,'Перерыв в показаниях ПЛК',PairAmber,False);
    if PairReadAt[Site]>0.0 then Link:='Нет данных ПЛК · '+PairSecondsText(Stamp-PairReadAt[Site])+' назад';
  end;
  LastGap:=PairLastBreak[Site];
  if LastGap<>'' then LastGap:='Был перерыв '+LastGap;
  if PairBreakAt[Site]>0.0 then LastGap:='Перерыв '+PairSecondsText(Stamp-PairBreakAt[Site]);
end;

function PairSpread(Site: Integer): string;
var N: Integer; V, Minimum, Maximum: Int64;
begin
  Result:='Разница RUN неизвестна'; Minimum:=4294967295; Maximum:=0;
  for N:=1 to 4 do begin
    if not PairRead(Site,'Pump'+IntToStr(N)+'RunMinutes',V) then Exit;
    if V<Minimum then Minimum:=V;
    if V>Maximum then Maximum:=V;
  end;
  V:=Maximum-Minimum;
  Result:='Разница RUN   '+IntToStr(V div 60)+' ч '+IntToStr(V mod 60)+' мин';
end;

{ Last good observation in each minute. Any known gap invalidates that minute. }
procedure PairPlot(Site: Integer; Pressure: Int64; Caption: TM_Text);
var Minute, I, J, Base, Low, High, Y0, Count: Integer; Stamp: Double; Point: TM_Text;
    Title: string; Repaint: Boolean;
begin
  Stamp:=SpControlSeconds; Minute:=Trunc(Stamp/60.0); Base:=Site*60;
  if (PairPlotAt[Site]=0.0) or (Stamp<PairPlotAt[Site]) or (Stamp-PairPlotAt[Site]>=3600.0) then
    for I:=Base to Base+59 do PairPlotMinute[I]:=-1;
  if (PairPlotAt[Site]>0.0) and (Stamp-PairPlotAt[Site]>10.0) then Pressure:=-1;
  PairPlotAt[Site]:=Stamp;
  J:=Base+(Minute mod 60);
  Repaint:=PairPlotMinute[J]<>Minute;
  if not Repaint and ((PairPlotPV[J]<0) or (PairPlotPV[J]=Pressure)) then Exit;
  PairPlotMinute[J]:=Minute; PairPlotPV[J]:=Integer(Pressure);
  Low:=1600; High:=0; Count:=0;
  for I:=Base to Base+59 do
    if (PairPlotMinute[I]>Minute-60) and (PairPlotMinute[I]<=Minute) and (PairPlotPV[I]>=0) then
    begin
      if PairPlotPV[I]<Low then Low:=PairPlotPV[I];
      if PairPlotPV[I]>High then High:=PairPlotPV[I];
      Count:=Count+1;
    end;
  Title:='Давление за час · нет данных';
  if Count>0 then begin
    if Low=High then Title:='За час · '+FormatFloat('0.00',Low/100.0)+' бар'
    else Title:='За час · от '+FormatFloat('0.00',Low/100.0)+' до '+FormatFloat('0.00',High/100.0)+' бар';
    if High-Low<10 then begin Low:=Low-5; High:=High+5; end;
  end;
  if Caption.Text<>Title then Caption.Text:=Title;
  Y0:=154+439*Site+196;
  for I:=0 to 59 do begin
    case Base+I of
__PLOT_OBJECTS__
      else Exit;
    end;
    J:=Base+((Minute+1+I) mod 60);
    if (PairPlotMinute[J]=Minute-59+I) and (PairPlotPV[J]>=0) and (Count>0) then
    begin
      Point.Y:=Y0-(PairPlotPV[J]-Low)*72.0/(High-Low);
      if not Point.Visible then Point.Visible:=True;
    end
    else if Point.Visible then Point.Visible:=False;
  end;
end;
