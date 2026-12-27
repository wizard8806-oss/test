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

function PairRead(Site: Integer; const Tag: string; var V: Int64): Boolean;
var Item: TM_Variable; Name: string;
begin
  Result:=False; V:=-1;
  if Site=1 then begin Result:=BenchRead(Tag,V); Exit; end;
  if Site<>0 then Exit;
  Name:=ProcessItemPrefix+Tag;
  try
    Item:=GetVariableByAddress(Name);
    if Item=nil then Exit;
    if not Item.Outer or not Item.IsGoodQuality or (Item.Address<>Name) then Exit;
    if LowerCase(Item.ComputerName)<>LowerCase(ProcessOPCHost) then Exit;
    if LowerCase(Item.OPCServerName)<>LowerCase(ProcessOPCServer) then Exit;
    if (Item.DecimalOffset<>0) or (Item.DecimalMultiplier<>1.0) then Exit;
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

function PairTarget(Site, Slot: Integer; var Raw: Int64): Boolean;
begin
  Result:=False; Raw:=-1;
  if Slot=0 then Result:=PairWord(Site,'PressureSP_x100',Raw) and (Raw<=1190) and (Raw mod 10=0)
  else if Slot=5 then Result:=PairWord(Site,'FollowersFrequencyRaw',Raw) and (Raw>=200) and (Raw<=500)
  else if (Slot>=1) and (Slot<=4) then
    Result:=PairWord(Site,'Pump'+IntToStr(Slot)+'ManualFrequencyViewRaw',Raw) and (Raw>=100) and (Raw<=500);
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
  PairRow[J]:=FormatDateTime('hh:nn:ss',Now)+'    '+Caption; PairInk[J]:=Ink;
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
