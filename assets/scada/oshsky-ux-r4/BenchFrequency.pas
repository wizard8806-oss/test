var
  BenchHzPending: array[1..4] of Boolean;
  BenchHzTarget, BenchHzCounter: array[1..4] of Int64;
  BenchHzAt: array[1..4] of Double;

function BenchParseHz(const Input: string; var Raw: Int64): Boolean;
var S: string; I, Digits: Integer; Point: Boolean;
begin
  Result:=False; Raw:=0; Point:=False; Digits:=0;
  S:=Trim(Input);
  if (Length(S)<2) or (Length(S)>4) then Exit;
  for I:=1 to Length(S) do
  begin
    if (S[I]='.') or (S[I]=',') then
    begin
      if Point or (Digits<>2) or (I<>Length(S)-1) then Exit;
      Point:=True;
    end
    else
    begin
      if (S[I]<'0') or (S[I]>'9') then Exit;
      Digits:=Digits+1;
      if (not Point) and (Digits>2) then Exit;
      Raw:=Raw*10+StrToInt(Copy(S,I,1));
    end;
  end;
  if not Point then Raw:=Raw*10;
  Result:=(Raw>=100) and (Raw<=500);
end;

function BenchFrequencyGate: Boolean;
var Code, Outputs, Mode, Phase: Int64;
begin
  Result:=False;
  if not BenchFresh then Exit;
  if not BenchRead('ManualOutputsVersion',Outputs) or (Outputs<>27110) then Exit;
  if not BenchRead('ManualCodeVersion',Code) or (Code<>27110) then Exit;
  if not BenchRead('StationMode',Mode) then Exit;
  if not ((Mode=20) or (Mode=21) or (Mode=22)) then Exit;
  if not BenchRead('RemoteVersion',Code) or (Code<>27432) then Exit;
  if not BenchRead('RemotePhase',Phase) or (BenchRemoteDraftCode<>0) then Exit;
  if (Phase<>0) and (Phase<>5) and (Phase<>6) then Exit;
  Result:=True;
end;

function BenchHzKey(Pump: Integer): string;
begin
  Result:='Pump'+IntToStr(Pump)+'ManualFrequencyViewRaw';
end;

procedure BenchEditFrequency(Pump: Integer; const Input, Client, UserLabel: string; UserID: Int64);
var V: TM_Variable; Raw, Previous: Int64; Why, Name, Tag: string;
begin
  if (Pump<1) or (Pump>4) then Exit;
  if not SpControlActor(Client,UserID,Why) then Exit;
  if not BenchParseHz(Input,Raw) then
  begin BenchHint.Text:='Введите от 10 до 50 Гц с точностью до 0,1 Гц.'; Exit; end;
  if not BenchFrequencyGate then
  begin BenchHint.Text:='Проверьте ручной режим, связь и незавершённые заявки стенда.'; Exit; end;
  if BenchHzPending[Pump] then Exit;
  Tag:=BenchHzKey(Pump);
  Name:='Стенд.Device1.'+Tag;
  if not BenchRead(Tag,Previous) or (Previous=Raw) then Exit;
  try
    V:=GetVariableByAddress(Name);
    if V=nil then Exit;
    if not V.Outer or not V.IsGoodQuality then Exit;
    if V.Address<>Name then Exit;
    if LowerCase(V.ComputerName)<>LowerCase(ProcessOPCHost) then Exit;
    if LowerCase(V.OPCServerName)<>LowerCase(ProcessOPCServer) then Exit;
    if (V.DecimalOffset<>0) or (V.DecimalMultiplier<>1.0) then Exit;
    if V.OriginalAsInt<>Previous then Exit;
    BenchRemoteLog(UserLabel+' / задание ПЧ '+IntToStr(Pump)+' / '+FormatFloat('0.0',Raw/10.0)+' Гц');
    BenchHzCounter[Pump]:=BenchLast;
    BenchHzPending[Pump]:=True; BenchHzAt[Pump]:=SpControlSeconds; BenchHzTarget[Pump]:=Raw;
    BenchHint.Text:='ПЧ '+IntToStr(Pump)+' · ожидается чтение задания '+FormatFloat('0.0',Raw/10.0)+' Гц';
    V.Value:=Integer(Raw);
  except
    BenchHint.Text:='Результат неизвестен. Сверьте задание на стенде.';
  end;
end;

procedure BenchFrequencyObserve;
var Pump: Integer; Raw: Int64; Good, Manual, Editable: Boolean; Display: string;
    Input: TM_Variable; Field: TM_Field;
begin
  Manual:=BenchFrequencyGate;
  for Pump:=1 to 4 do
  begin
    Display:='—';
    Good:=BenchFresh and BenchRead(BenchHzKey(Pump),Raw);
    if Good and (Raw>=100) and (Raw<=500) then Display:=FormatFloat('0.0',Raw/10.0);
    if BenchHzPending[Pump] then
    begin
      if (not Good) or (not Manual) or (SpControlSeconds<BenchHzAt[Pump])
         or (SpControlSeconds-BenchHzAt[Pump]>15.0) then
      begin
        BenchHzPending[Pump]:=False;
        BenchHint.Text:='ПЧ '+IntToStr(Pump)+' · задание не подтверждено. Сверьте на стенде.';
      end
      else if (BenchLast<>BenchHzCounter[Pump]) and (Raw=BenchHzTarget[Pump]) then
      begin
        BenchHzPending[Pump]:=False;
        BenchHint.Text:='ПЧ '+IntToStr(Pump)+' · прочитано задание '+Display+' Гц. Фактическая частота показана отдельно.';
      end;
    end;
    Editable:=Good and Manual and not BenchHzPending[Pump];
    case Pump of
      1: begin Input:=BenchHzDraft1; Field:=BenchHzEntry1; end;
      2: begin Input:=BenchHzDraft2; Field:=BenchHzEntry2; end;
      3: begin Input:=BenchHzDraft3; Field:=BenchHzEntry3; end;
      4: begin Input:=BenchHzDraft4; Field:=BenchHzEntry4; end;
    end;
    if not Input.Outer then
    begin
      if Input.Archiving then Input.Archiving:=False;
      if Input.AsStr<>Display then Input.Value:=Display;
      if Field.Enabled<>Editable then Field.Enabled:=Editable;
    end
    else Field.Enabled:=False;
  end;
end;
