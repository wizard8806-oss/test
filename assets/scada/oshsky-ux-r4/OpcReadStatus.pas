function KutDaField(const Prefix, Tag, Caption: string; Expected: Int64): string;
var V: TM_Variable; N: Int64; A: string;
begin
  Result:=Caption+' — сбой';
  try
    A:=Prefix+Tag;
    V:=GetVariableByAddress(A);
    if V=nil then begin Result:=Caption+' — нет тега'; Exit; end;
    if not V.Outer then begin Result:=Caption+' — без OPC'; Exit; end;
    if V.Address<>A then begin Result:=Caption+' — иной адрес'; Exit; end;
    if LowerCase(V.ComputerName)<>LowerCase(ProcessOPCHost) then
    begin Result:=Caption+' — другой ПК'; Exit; end;
    if LowerCase(V.OPCServerName)<>LowerCase(ProcessOPCServer) then
    begin Result:=Caption+' — иной OPC'; Exit; end;
    if not V.IsGoodQuality then begin Result:=Caption+' — нет GOOD'; Exit; end;
    if (V.DecimalOffset<>0) or (V.DecimalMultiplier<>1.0) then
    begin Result:=Caption+' — масштаб'; Exit; end;
    N:=V.OriginalAsInt;
    if (N<0) or (N>65535) then begin Result:=Caption+' — вне шкалы'; Exit; end;
    Result:=Caption+' '+IntToStr(N);
    if (Expected>=0) and (N<>Expected) then
      Result:=Result+' ≠ '+IntToStr(Expected);
  except
    Result:=Caption+' — сбой';
  end;
end;

function KutDaDetails(const Prefix: string): string;
begin
  Result:=KutDaField(Prefix,'MapVersion','Карта',32)+' · '+
          KutDaField(Prefix,'PlcSchemaVersion','Схема',27110)+' · '+
          KutDaField(Prefix,'PlcAliveCounter','Счётчик',-1);
end;
