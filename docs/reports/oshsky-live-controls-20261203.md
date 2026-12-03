# Ошский — сквозные управляющие проверки, 03.12.2026

Среда HOME-PC/user, WinProLadder PLC r1k уже установлен, SK-102CE HMI r1g USB,
SCADA native r8 отдельная TEST-копия, действующие OPC117r2/Gateway/GSM.
Проверенная база Git2c26b11, handoff-ветка codex/project-handoff-2026-10-31.

| Пункт | Фактический результат |
|---|---|
| HMI выбор/подтверждение при настоящем code0/inhibit1 | PASS передачи и zero-reconcile: ticket3/source1/drive1, phase9/reason14, inhibit1→0, свежий собственный0. Без FC06 по данной ветви. |
| HMI сброс настоящей Err09 | НЕУСПЕШНО: ticket4/source1/drive1/prior9, phase6/reason9, inhibit1. Ответ обмена0, station/function262=0x0106; после ответа свежий собственный код9. Пользователь: «авария сохранилась код9». |
| SCADA сброс | Ещё не выполнен; отдельная native TEST-копия собрана/Compile, Client авторизован, свежий код9 виден. |
| HMI/SCADA MANUAL Пуск/Стоп | Ещё не проверены сквозным опытом на полной программе. |
| SCADA AUTO/местный возврат | Ещё не проверены на реальном селекторе/полной программе. |

Первый HMI выборticket2 истёк за время ответа пользователя; это штатный timeout,
не отказ передачи. Повторный ticket3 подтверждён и завершил сверку нулевого состояния.
Затем пользователь по конкретной инструкции нажал штатный Пуск самого стендового ПЧ1:
на дисплее9, PLC ownQ1/новая sequence/code9, станцияSTOP/частота0.
Это аппаратная проверка HMI-сброса; не подмена fault/quality/inhibit.
Нажатие HMI выбора/подтверждения ticket4 не очистило ошибку. Повтор команды не выполнялся.

Фактическая диагностика после отказа:
ResetReplyStatus=0, ResetReplyStationFunction=262 (ПЧ1/FC06),
ResetVerifiedFromSeq=9680; собственная sequence9961, ownQ1/code9.
По проверенным native мнемоникам установленной базы R3808=3 (PDU0x0002),
R3818=7. Поэтому гипотеза прежнего адреса0x2000 здесь не подтверждается.
Это проверка исходной загруженной программы, не новый RAM-readback этих двух слов.
Причина сохранения Err09 пока НЕ установлена. Нельзя называть её устранённой
или обвинять HMI: источник1/новый ticket/адресный ответ получены.

Запрошено одно физическое действие: на самом ПЧ1 один штатный Стоп,
без нового Пуска; сообщить, осталась ли9/появилось ожидание. Ответ пока ожидается.
До него дальнейшие зависимые команды не отправляются. Не делать автоматический
повтор сброса, не форсировать входы/защиты. Программатор не подключён: Port0 занят HMI,
COM28 в этой фазе не открывался. Сохранить текущий retained ticket4; не откатывать all8.

SCADA:
C:\\Users\\user\\Documents\\Simple-Scada 2\\Projects\\oshsky_r8_live_control_native_TEST_ONLY

Native SaveAs/CompileAll PASS; все тела скриптов совпадают с production r8,
TEST-БД oshskyjointbenchnov, Servers.ssr совпадает с прежним production RW.
Whitelist OPC не расширен. Client авторизован штатным Оператором,
живой код9/STOP/свежесть видны. Рабочий архив/production r8 не переключались.
В отдельном UNVERIFIED буфере найден случайный префикс «код» перед interface.
Буфер сохранён C:\\Users\\user\\Documents\\Simple-Scada 2\\Projects\\oshsky_r8_control_buffer_UNVERIFIED,
не запускался и не компилировался после обнаружения. Для опыта заново выбрана
чистая сохранённая копия, все тела скриптов независимо сравнены с production,
CompileAll green. На время ответа пользователя свои окна минимизируются.

[Переходы реального PLC](assets/oshsky-live-controls-20261203/hmi-reset-transitions-selected.json),
[ответ](assets/oshsky-live-controls-20261203/reset-reply-actual.json),
[Client](assets/oshsky-live-controls-20261203/control-operator-login-retry.png),
[Compile](assets/oshsky-live-controls-20261203/control-native-compile-result.png).

Оставлены для продолжения: собственный SKTool8044 с итоговой r1g;
SCADA Editor12012 и Client11808 тестовой копии минимизированы;
read-only cache observer14240. Simulator закрыт. Пользовательские
SKTool11472/WinPro7228 и Gateway13800/OPC8916/collector6816 сохранены.
Ни новой PLC-загрузки, ни подмены счётчиков/архива в этом этапе не было.
