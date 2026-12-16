var
  OdTimes, OdPlcEvents, OdRadioEvents: array[0..5] of string;
  OdHistoryCount: Integer;
  OdPrevPlc, OdPrevRadio: string;

procedure OdRemember(const Stamp, PlcState, RadioState, PlcCaption, RadioCaption: string;
  ObservationGap: Boolean);
var I: Integer;
begin
  if (OdHistoryCount > 0) and (not ObservationGap) and
     (OdPrevPlc = PlcState) and (OdPrevRadio = RadioState) then Exit;
  if OdHistoryCount = 6 then
  begin
    for I := 0 to 4 do
    begin
      OdTimes[I] := OdTimes[I + 1];
      OdPlcEvents[I] := OdPlcEvents[I + 1];
      OdRadioEvents[I] := OdRadioEvents[I + 1];
    end;
    OdHistoryCount := 5;
  end;
  OdTimes[OdHistoryCount] := Stamp;
  if ObservationGap then OdTimes[OdHistoryCount] := Stamp + ' *';
  OdPlcEvents[OdHistoryCount] := PlcCaption;
  OdRadioEvents[OdHistoryCount] := RadioCaption;
  OdPrevPlc := PlcState;
  OdPrevRadio := RadioState;
  Inc(OdHistoryCount);
end;
