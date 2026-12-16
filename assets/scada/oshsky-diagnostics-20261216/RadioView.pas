procedure OdClearRadio;
begin
  OdSignal.Text := '—';
  OdNetwork.Text := '—';
  OdVoltage.Text := '—';
  OdRadioAge.Text := '—';
  OdRadioCode.Text := 'CSQ —';
  OdRadioState.Text := 'Нет показаний';
  OdRadioState.Color := RGB(55, 47, 35);
end;

procedure OdShowRadio(Age, Signal, Rat, Millivolts: Int64; const Net: string);
begin
  OdRadioAge.Text := IntToStr(Age) + ' с назад';
  OdVoltage.Text := FormatFloat('0.000', Millivolts / 1000.0) + ' В';
  OdRadioCode.Text := 'CSQ ' + IntToStr(Signal) + ' / RAT ' + IntToStr(Rat);
  OdSignal.Text := '—';
  if Signal <> 99 then OdSignal.Text := IntToStr(Signal);
  OdNetwork.Text := '—';
  if Rat <= 2 then OdNetwork.Text := Net;
  OdRadioState.Color := RGB(55, 47, 35);
  if (Signal = 99) and (Rat > 2) then OdRadioState.Text := 'Часть данных'
  else if Signal = 99 then OdRadioState.Text := 'Уровень неизвестен'
  else if Rat > 2 then OdRadioState.Text := 'Сеть неизвестна'
  else if Signal < 12 then OdRadioState.Text := 'Слабый сигнал'
  else
  begin
    OdRadioState.Text := 'Есть показания';
    OdRadioState.Color := RGB(21, 51, 55);
  end;
end;
