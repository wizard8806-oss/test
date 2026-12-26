function BenchRead(const Tag: string; var Value: Int64): Boolean;
var V: TM_Variable; Address: string;
begin
  Result:=False;
  Value:=-1;
  Address:='Стенд.Device1.'+Tag;
  try
    V:=GetVariableByAddress(Address);
    if V=nil then Exit;
    if not V.Outer then Exit;
    if V.Address<>Address then Exit;
    if LowerCase(V.ComputerName)<>LowerCase(ProcessOPCHost) then Exit;
    if LowerCase(V.OPCServerName)<>LowerCase(ProcessOPCServer) then Exit;
    if not V.IsGoodQuality then Exit;
    if (V.DecimalOffset<>0) or (V.DecimalMultiplier<>1.0) then Exit;
    Value:=V.OriginalAsInt;
    Result:=(Value>=0) and (Value<=4294967295);
  except
    Value:=-1;
    Result:=False;
  end;
end;

function BenchProgress(Valid: Boolean; Counter: Int64; Stamp: Double): Boolean;
var Delta: Int64;
begin
  Result:=False;
  if (not Valid) or (Counter<0) or (Counter>65535) then begin
    BenchPrimed:=False; BenchSteps:=0; Exit;
  end;
  if (not BenchPrimed) or (Stamp<BenchTick) or (Stamp-BenchTick>10) or
     (Stamp-BenchMoved>=15) then begin
    BenchPrimed:=True; BenchSteps:=0;
    BenchLast:=Counter; BenchTick:=Stamp; BenchMoved:=Stamp;
    Exit;
  end;
  BenchTick:=Stamp;
  if Counter<>BenchLast then begin
    Delta:=Counter-BenchLast;
    if Delta<0 then Delta:=Delta+65536;
    if Delta>60 then BenchSteps:=0
    else if BenchSteps<2 then BenchSteps:=BenchSteps+1;
    BenchLast:=Counter; BenchMoved:=Stamp;
  end;
  Result:=BenchSteps=2;
end;

function BenchFresh: Boolean;
var Map, Schema, Counter: Int64; Good: Boolean;
begin
  Map:=-1; Schema:=-1; Counter:=-1;
  Good:=BenchRead('MapVersion',Map) and (Map=32) and
    BenchRead('PlcSchemaVersion',Schema) and (Schema=27110) and
    BenchRead('PlcAliveCounter',Counter);
  Result:=BenchProgress(Good,Counter,SpControlSeconds);
end;

procedure BenchPaint;
var Map,Schema,Counter,Mode,PV,SP,Source,OK,Mask,Hours,F,Q: Int64;
    Good,Live,HzGood,PVGood,SPGood: Boolean;
    N: Integer;
    Num,Hz,Run,Minutes: string;
begin
  Map:=-1; Schema:=-1; Counter:=-1;
  BenchStatus.Text:='Нет данных';
  BenchCounter.Text:='Счётчик ПЛК   —';
  BenchPV.Text:='—'; BenchSP.Text:='—';
  BenchMode.Text:='Режим работы: Нет данных';
  Good:=BenchRead('MapVersion',Map) and BenchRead('PlcSchemaVersion',Schema);
  if Good and ((Map<>32) or (Schema<>27110)) then begin
    Good:=False; BenchStatus.Text:='Несовместимая карта ПЛК';
  end;
  if Good then Good:=BenchRead('PlcAliveCounter',Counter) and (Counter<=65535);
  Live:=BenchProgress(Good,Counter,SpControlSeconds);
  if Good then begin
    BenchCounter.Text:='Счётчик ПЛК   '+IntToStr(Counter);
    BenchStatus.Text:='Нет данных · ожидается движение счётчика стенда';
  end;
  if Live then begin
    BenchStatus.Text:='Счётчик стенда обновляется';
    if BenchRead('StationMode',Mode) then BenchMode.Text:='Режим работы: '+StationModeName(Mode);
  end;
  PVGood:=Live and BenchRead('PressureSourceOK',OK) and (OK=1) and
    BenchRead('PressureSource',Source) and (Source>=1) and (Source<=4) and
    BenchRead('PressurePV_x100',PV) and (PV<=1600);
  SPGood:=Live and BenchRead('PressureSP_x100',SP) and (SP>=10) and (SP<=1190) and ((SP mod 10)=0);
  if PVGood then begin
    BenchPV.Text:=FormatFloat('0.0',PV/100.0);
    BenchTrendPressurePVBar.Value:=PV/100.0;
  end;
  if SPGood then begin
    BenchSP.Text:=FormatFloat('0.0',SP/100.0);
    BenchTrendPressureSPBar.Value:=SP/100.0;
  end;
  BenchOverview.Text:='Контрольный стенд     '+BenchMode.Text+'     Давление   '+BenchPV.Text+
    ' бар     Уставка   '+BenchSP.Text+' бар     →  Стенд';
  BenchTrendPressurePVBar.Archiving:=PVGood;
  BenchTrendPressureSPBar.Archiving:=SPGood;
  if not (Live and BenchRead('PumpRunOutputMask',Mask)) then Mask:=-1;
  for N:=1 to 4 do begin
    Num:=IntToStr(N); Hz:='—'; Minutes:='—'; Run:='Нет данных';
    if (Mask>=0) and (Mask<=15) then begin
      if (Mask and (1 shl (N-1)))<>0 then Run:='Есть команда RUN' else Run:='Нет команды RUN';
    end;
    if Live and BenchRead('Pump'+Num+'RunMinutes',Hours) then
      Minutes:=FormatFloat('0.0',Hours/60.0);
    HzGood:=Live and BenchRead('Vfd'+Num+'FreqState',Q) and
            BenchRead('Vfd'+Num+'FreqRaw',F) and
            (((Q=1) and (F=0)) or ((Q=2) and (F>0) and (F<=5990)));
    if HzGood then Hz:=FormatFloat('0.0',F/10.0);
    case N of
__BENCH_PUMPS__
    end;
  end;
end;
