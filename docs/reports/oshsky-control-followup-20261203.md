# Ошский — продолжение управления и кандидаты r1l/r8a, 03.12.2026

Проверенная база Git3c0d84f, handoff-ветка codex/project-handoff-2026-10-31.
Среда HOME-PC/user, физические PLC/HMI/AC590 и реальный OPC/GSM. Синтетические
тесты выполнялись отдельно в памяти, TEST-SQL не является рабочим архивом.

| Проверка | Результат |
|---|---|
| После местного Стоп на ПЧ | Пользователь code0; OPC ownQ1/code0 подтвердил. |
| SCADA выбор/подтверждение нулевого состояния | Source2/ticket8, Оператор подтвердил19:23:33.608, phase9/reason14/inhibit0 в19:23:42.747. Это zero-reconcile, не сброс активной ошибки. |
| Ручной режим HMI | ФизическийX9 приX8=0, mode21; при ручной частоте0 Пуск запрещён. После ввода35.0 R2180=350/GOOD, Пуск доступен. |
| HMI Пуск | RUNmask1/mode22, затем настоящая Err09/ownQ1 при сохранённом RUNmask1. Удержание RUN — незакрытый дефектr1k. |
| HMI Стоп | Одно нажатие сняло выход: пользователь «погас», OPC RUNmask0/mode21. |
| Возврат STOP | Пользователь выполнил; fresh20:15 mode0/RUNmask0, Err09 оставлена. |
| SCADA ненулевой сброс, MANUAL Пуск/Стоп, AUTO/местный возврат | Ещё не закрыты. Повторный RUN сейчас не запрашивался. |

Неподключённое реле не доказывает X1=0: в фактической маске7624 нет bit5
«ПЧ1 не готов». Подтверждённой первой причиной запрета был R2180=0 вне диапазона10–50Гц.
Физическое состояниеX1 отдельно не прочитано. Защиты/входы не форсировались.

## PLC-кандидат

C:\\Users\\user\\CodexProjects\\pump-station\\.worktrees\\station002-fault-reset-local-15\\_release_private\\Ошский_ПускСтоп_2026-12-03\\station_4p_oshsky_remote_control_r1l_native.pdw

214614байт, SHA256 9635f8366e6b29836b899b5b584960068bb022ada4a6dfe33ea44c5414b316fc.
Исходная r1k SHA d356e818c65bd11b7d8834953a2518ee2935eed45d681a05b9528f223d02f67e сохранена.

Свежий ненулевой собственный код фиксирует существующий retained inhibit только
своего физическогоПЧ. Он снимает его выход и ручной запрос через прежние guards.
Новая ошибка того же кода не создаёт лишнего звукового события. Ноль/неизвестность
не снимают inhibit без прежнего операторского reset/reconcile.
В целях сохранения памяти удалены избыточные bootMOV к безусловно очищаемым
mailboxes/публикуемомуR3796. Начальный диагностический BASE_SEQ вphase0 теперь
может сохранять прежнее значение; перед использованием вphase4 он, как прежде,
записывается вphase8. Контракты, значения команд, serial-таблицы не менялись.

Шесть изменённых сетей: CSR002/003 и CNF051/058/065/072.
Все9 native table-records и все прочие не-кодовые metadata совпадают сr1k.
20219 использованных/4 свободныхWORD, прирост программы0байт.
4unit-теста воспроизвели старый дефект и прошли после правки.
Дополнительно исполнены действительные candidate-байткоды: для каждого адресата
сняты только егоY и ручной latch, остальные3сохранены. Это модельная проверка.
Native F8, SaveAs, reopen и повторныйF8:0ошибок/25старыхW85.
Старый вспомогательный unpack отказал из-за padding полной программы; его
результат не использован как доказательство. Проверены native metadata напрямую.

**В контроллер r1l ещё не загружена.** ActualOnline, свежая программа и all8-backup
ещё предстоят после физического переключения кабеля. Сохранить ticket8,
частоту350 и текущие данные; не возвращать старый all8 ради прежних счётчиков.

## SCADA-кандидат

C:\\Users\\user\\Documents\\Simple-Scada 2\\Projects\\oshsky_remote_control_r8a_native

В StationDiagnostics изменена одна строка: старый терминальный ответ с базовым
ticket не уничтожает новый draft, ожидающий новый номер. Регрессионный тест
реальной Pascal-ветви RED→GREEN4/4. Остальные тела, ACL/Variables/OPC неизменны.
Native Compile/SaveAs/reopen выполнены; production не активирована.
Хеши Project/Scripts/Compiled находятся в [scope-proof](assets/oshsky-control-followup-20261203/r8a-native-scope-proof.json).

В отдельной TEST-копии подтверждён реальный source2/ticket8 и zero-reconcile.
Специальные traceTEST_ONLY сообщения не появились вSQL; загрузка именно
трассировочного кода не доказана. Не использовать название Editor как BOOT-proof.
Все TEST-модули/Client остановлены, собственный SCADAEditor закрыт.

[Реальные переходы RUN/ошибки/STOP](assets/oshsky-control-followup-20261203/manual-run-transitions.json),
[SQL zero-reconcile](assets/oshsky-control-followup-20261203/test-sql-reset-result.tsv),
[F8 сохранённойr1l](assets/oshsky-control-followup-20261203/r1l-reopened-f8.png),
[память](assets/oshsky-control-followup-20261203/r1l-native-memory.png),
[scope PLC](assets/oshsky-control-followup-20261203/r1l-native-scope-proof.json),
[модель четырёх адресатов](assets/oshsky-control-followup-20261203/r1l-fault-trip-model-proof.json).

Следующее запрошенное действие: программатор ПК вPort0 вместоHMI; USBHMI и
модем оставить,Err09 не сбрасывать. До подтверждения COM28 не открывать.
WinPro12184/HWND853536 — собственная offline r1l; пользовательскийWinPro7228 сохранён.
HMIEditor8044/r1g оставлен, Simulator закрыт. Gateway/OPC/collector сохранены.
