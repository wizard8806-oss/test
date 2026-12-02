# Ошский: новый RUN из code0, writer-аудит и холодное сохранение STOP

02.12.2026, HOME-PC\user, Windows/МСК. База и проверенный origin:
90f1b3d0ffd89337a5d5b24db575b00369b089f8. Ветка codex/telemetry-r19-local-20261117.
Действия ниже выполнены локальным Codex. Выключение питания сообщил
пользователь, разрыв и возврат подтверждены прямой записью COM28.
Это промежуточная приёмка; production r1j не загружалась.

## Реальный AC590: новый цикл завершён

На сохранённой ACTUATING r3 выполнен ровно один дополнительный Пуск.
17:03:09: состояние3, код0, частота0, ток0; при временном F0-00=2
повторное чтение17:03:28 также дало0. FC06/PDU0x0002=1 дал свежий код9;
STOP=6 оставил остановленное состояние3/9/0Гц/0А. RESET=7:
17:03:53 свежий код0. 17:04:03 F0-00 возвращён0 с readback,
конец3/0/0Гц/0А. Защиты не отключали, другие адреса команд не подбирали.
Это реальная новая9 от Пуска, затем её реальный сброс; вращение двигателя
не подтверждено. Повторять RUN ради этого пункта больше не нужно.

[14 selected-завершений](oshsky-clean-start-and-writer-audit-20261202/clean-start-real-responses.json)
содержат реальные native WR0/0106 и WR0/0103, часы и прочитанные слова.
Полного raw RTU/CRC/sniffer-захвата нет, dispatch не выдаётся за wire echo.

ACTUATING r3:
C:\Users\user\AppData\Local\CodexBackups\OshskySelectiveReset\20261202_ac590_a827e8a\oshsky_ac590_M900G_LIVE_BENCH_ACTUATING_r3_native.pdw
—131163байта/SHA256 c9a559088cf6e24ef91db474befbed1c9c4e0663d8676b2f0e0ffaf2f64042f2.
Native F8 0ошибок/25предупреждений,3591used/16632free.
После all8 Restore повторный Online r5 без mismatch;17:11:19→21
счётчики4→6,21572/27432,D3605=D3606=0,WY0=0.

## Полный статический writer-аудит сохранённой r1j

Production файл:
C:\Users\user\CodexProjects\pump-station\.worktrees\station002-fault-reset-local-15\_release_private\Ошский_ПускСтоп_2026-12-01\station_4p_oshsky_remote_control_r1j_local_auto_native.pdw
—214614байта/SHA256 57d6bfdffde669cc2fe2969957146aed1581fac9b53a14f4f26e4c902e081fb3.
Прежний native F8 0/25,20215used/8free; источник не менялся.

Разобраны все11247инструкций/2816сетей,39BT_M с шириной N+1, двойные
операции,12FUN150 с WR8, conservative PID-диапазоны, битовые алиасы/таймеры.
Все101эффект нового командного хранилища принадлежат75проверенным65.CMD
и точной30.CMDL001; неожиданных локальных писателей нет. Замкнуты указатели
9ROM-таблиц и34возможных RX-диапазонов с распространением неизвестных
полученных слов; попаданий в новое хранилище нет. Порядок65.K32→65.K32A
проверен: второй rung с тем же gate обрезает скопированный заголовок до
одного пакета перед потребителями.

HMI IN —20байт/10слов R3640..49 только чтение; макросы совпали, чужих
WM/WR-алиасов нет; три trigger-переноса сохраняют однословные mute/reset.
SCADA remote writer ограничен R3640/R3641. Production OPC имеет ровно
пять согласованных RW endpoints: уставка/две почты reset/две remote.
[Итог без полных дампов](oshsky-clean-start-and-writer-audit-20261202/r1j-writer-audit-summary.json).
Полные байткоды, мнемоники и данные остаются приватными.

Это аудит сохранённой модели и initialized descriptor closure, не
измерение полного production-цикла, произвольных внешних программ/проводки.
D4044 и R4044 различаются; оснований менять прежний D4044 guard нет.

## Исправлена несовместимость сохранённого OPC

В production117 тег3648 назывался RemoteAutoHold, native r7 читает
RemoteAliveCounter. TEST_ONLY128 уже имел новое имя, поэтому тестовая
пара не подтверждала исправность сохранённой production-пары.

Отдельная native-копия:
C:\ProgramData\InSAT\MasterOPC Universal Modbus Server\SERVERCFG\oshsky_remote_control_117_r2_native.mbp
—10422байта/SHA256 4aef513d840d71810316e474453f482c5ad3ad8974a13f000d753da1ede43400.
SaveAs/отдельный запуск/повторное открытие/runtime GOOD192,1721→1728.
Адрес3648/ReadOnly и остальные116тегов прежние.
[Native-proof](oshsky-clean-start-and-writer-audit-20261202/opc117-r2-native-proof.json).
Исходная117 SHA264ea947…8375 сохранена.

После рестартов OPC воспроизвёлся Gateway stale-client: listener50008 был,
TCP-клиента/свежих данных не было. Только Main7058 штатно Stop/Start при
отсутствии других Main-клиентов восстановил канал. Gateway13800 и
collector6816 не перезапускались. Корень отказа переподключения не исправлен.
В конце возвращены байт-в-байт128r2/startup-pointer; MPS PID12004.
ProductionSCADA/рабочий архив на receiver не включали.

## Настоящий Client и второй монитор

Trace TEST_ONLY открыта штатным Editor, Compile/Save/Start и вход Оператора
через существующий DPAPI выполнены, секрет не выводился. Отдельная БД
oshskyjointbenchnov, production r7 не активировалась. Station/Пуск-Стоп
показали свежие синтетические значения receiver. AUTO Пуск в MANUAL
отклонён: «Физический режим не разрешает выбранное действие»; R3640/41,
счётчики приёма,D3605/6 и выходы0. Новых положительных команд Client в этом
проходе не посылал, прежняя приёмка10команд сохранена.

Второй монитор полностью доступен: реальный снимок1920×1080, чтение и
точное управление; перенос окон не требовался.
[Станция TEST_ONLY](oshsky-clean-start-and-writer-audit-20261202/client-station-TEST_ONLY.png),
[управление TEST_ONLY](oshsky-clean-start-and-writer-audit-20261202/client-remote-TEST_ONLY.png),
[отказ режима](oshsky-clean-start-and-writer-audit-20261202/client-wrong-mode-denied.png).

Первый Editor запущен с неверным working directory: Save/Start дал
EOSFileNotFound/uShellExecute. Модель до/после сохранена; повторный запуск
из установленного каталога исправил запуск. Двухминутный authorization
timeout Client отличён от отказа GSM/ПЛК. В Server-log была пауза8390мс
при неактивных проектах, её причина отдельно не установлена.
Эпизоды не скрыты последующими успешными проверками.

## Реальный холодный retain и STOP→AUTO

Безопасный native:
C:\Users\user\AppData\Local\CodexBackups\OshskySelectiveReset\20261202_retained_AUTO_90f1b3d\oshsky_retained_AUTO_r1_native_TEST_ONLY.pdw
—108876байт/SHA256 e63925b52c5e606feb981a35c220238cc2b8a1377aecab7150d9e01a8465fc51.
SaveAs/независимый reopen/F8 0ошибок/24предупреждения,
829used/19394free. Сохранённые тела сетей равны сборке. Native исходные
AUTO/STOP r1j и75сетей команд без ремапаD3605/D3606. НетY/Modbus-workers/
команд ПЧ; режим синтетический черезR3772, AUTO при boot — условие опыта.

Через OPC подтверждён STOP2,ticket2,phase5. Первый ticket1 истёк без
Confirm из-за ошибочного имени тега в новом TEST_ONLY helper; исправлен
фактический RemoteAction. STOP1 не засчитан, автоповтора не было.

Пользователь выключил только ПЛК на10с. Непрерывный read-only COM28:
20:10:34 clock1095,D3605=2,D3606=1,M320=0; пять таймаутов20:10:37..48;
20:10:50 clock0,D3605=2,D3606=1,M320=0,volatile mailbox/ticket0.
Далее clock рос, retained STOP сохранился, выходы0.
20:13:49 selectorSTOP;20:13:50 D3606=0 после штатногоT51;
20:14:13 selectorAUTO иM320=1 приD3605=2/выходах0.
[Фактический протокол](oshsky-clean-start-and-writer-audit-20261202/cold-retain-real-proof.json).

OPC/GSM после питания восстановились без рестарта:
20:12:50→20:13:00 GOOD,own118→126. Ранний selector-запрос отклонён
guard как Bad/stale cold-test identity без записи; после независимого
чтения свежести выполнен новый шаг. Свежесть не ослабляли.
Retained память/штатныйT51 подтверждены на CPU; физический selector,
вся production-программа и нагрузка этим не приняты.

## Возврат, сохранность и остаток

Native all8 Restore Complete:
C:\Users\user\AppData\Local\CodexBackups\OshskySelectiveReset\20261202_retained_AUTO_90f1b3d\r5_all8_before_retained_auto.fsb
—21543байта/SHA256 0d5422ff44b2f2ab634855688a523a685013358b45caa37f8a0bce8ec4ac195a.
Повторный Online с дисковойr5 без mismatch:2513used/17710free,SyntaxOK.
20:42:47→49 direct21572/27432,clock502→504,D3605=D3606=0,WY0=0.
CPU r5, не productionr1j.

20новых unit-проверок PASS: decoder/overlap/указатели,OPC alias/access/адреса,
retained STOP/STOP→AUTO/запреты/no hardware writes.
HMIr1f/SCADAr7 — прежние сохранённые файлы:
HMI5637570/SHA1cd44582566411627aed6ad2bcd4bb6f799299b76b84768f10885f25b5b0f85a;
SCADA program.exs SHAa3f04cf82c348cac2c888f4e1e2b1aeab24deefb4a0c0a23aa19ea4b859fb80c.
Повторные Compile/Simulator без изменения не выдаются за новый прогон.

Свои traceEditor7380/Client2960/coldWinPro12984 закрыты после приватных
копий; пользовательские окна не тронуты. Оставлены WinPro10448r5 OFFLINE,
HMI8044/Simulator11116,OPC12004,Gateway13800,collector6816.
Productionr7/физическаяHMI/выездной ZIP не заменены. ZIP SHA вновь проверен:
353edbed810a4306b82b6261a24122ca771153152e000bc91ce73749bca5402a.

Остались: production-пара при выключенномTEST/observer и правильномOPC117r2;
сопоставимый полный цикл/опрос; физическаяHMIr1f,клики/блокировки и
звук45–60мин; фактический selectorAUTO/STOP/каскад; M900G под нагрузкой/
адресный сброс с сохранением остальныхRUN. Выездной комплект пока не заменять.
При переходе с receiver выключить TESTServer/убрать TESTendpoints: оставшийся
R3839 marker нельзя считать достаточным допуском тестовых писателей на production.
