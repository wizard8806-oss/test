## 02.12.2026 — native r1h / r1f / SCADA r7: собственный heartbeat сервиса

После сквозных10команд предыдущего контракта27431 найден отдельный дефект доступности: статический маркер R3642 может сохраниться после возврата старого PLC, а общий heartbeat продолжает двигаться. RED на **сохранённом HMI r1e C-коде** подтвердил ложный status2 при неподвижном сервисе. Для новой версии27432 словоR3648 теперь копирует R2840 **самим командным сервисом**; D3606 AUTO-hold сохранён без изменений, новый источник не занимает дополнительных WORD. HMI и SCADA проверяют движение своего сервисного heartbeat, общий свежий ответ/режим/версия/владелец/повторные чтения и прежние guards сохранены. Адреса почтR3640/3641 не менялись. Это несовместимая с27431 версия контракта: прежние файлы сохранены отдельно.

Native PLC r1h:214636байт,SHA256 `22c83a91e69c62eabb1241504535318a2bda038f0e73c6520c4b0bacc8832796`, SaveAs/независимое открытиеPID1600/F8 **0/25**, nativeimage совпал с кандидатом, все тесты сохранённого байткода PASS; занято20219/free4WORD. **Не загружен.** Native HMI r1f:5637570байт,SHA256 `1cd44582566411627aed6ad2bcd4bb6f799299b76b84768f10885f25b5b0f85a`; reopenPID8044, явно просмотренный ScriptCompile HMI0/0 иlocal0/0, полныйCompile успешен, настоящий Simulator1024×600, сохранённыйC GREEN включая frozen-service/common-moving. Нативный запуск требует working-directory `C:\Program Files (x86)\SKTOOL7.1`; из иной папки отдельный наш процесс ошибочно сообщал model.dat damaged. Установка не менялась; неоткрывший проекта свой процесс11604 закрыт, буферов проекта в нём не было.

SCADA `C:\Users\user\Documents\Simple-Scada 2\Projects\oshsky_remote_control_r7_native`: SaveAs/переход черезr6/reopen/CompileAll green; program.exs758461байт,SHA256 `a3f04cf82c348cac2c888f4e1e2b1aeab24deefb4a0c0a23aa19ea4b859fb80c`; регрессия исходных7страниц/прав/событий/трендов PASS, production не активирована. Отдельная TEST_ONLY-копия содержит pure self-test native-функции heartbeat и gateBench21572; CompileAll green/SaveAs в работе, ещё не активирована.

Нативный receiver r5:117116байт,SHA256 `868f56ce961acfa3448a4296fbefc585a98b5ec23c9977571c840f383bb514e4`, отдельныйSaveAs/reopen/F8 0/25, VM всей программы PASS, нетY/D-write/TX; guard10 замораживает только сервисный heartbeat. **Пока не загружен**: CPU остаётсяr4TEST_ONLY/27431, физическаяHMI прежняя. NativeWinPro определяется PID9788/HWND4984330/полным именем проекта; глобальный foreground-поиск не используется.

Сопоставимый read-only GSM-замер на **одном и том же r4CPU**, Client/TEST-проект остановлены: исходныйOPC107 120/120GOOD, median6.185с/max6.288с; новыйOPC117 120/120GOOD, median6.574с/max7.944с. Прибавка median0.389с/6.3%, это не production-цикл PLC и не статистика под нагрузкой. Первый baseline не засчитан: native ожидал подтверждения стартового профиля. После подтверждения повторный валидный прогон выполнен; хеши107и117 не изменились. Сейчас работает сохранённыйOPC107/Gateway13800/collector6816; SCADA TEST остановлена. Новые117r2/129TEST_ONLY пока только подготовлены, без более частого опроса/изменения таймаутов.

Следом после этой публикации: сверить Git/HANDOFF, загрузить только проверенный receiver r5 без таблиц, штатно сохранить/открыть совместимые OPC-профили, запустить только TEST_ONLY и проверить собственный heartbeat/запрет при его остановке/возврат без повторов. Полные пути, реальные кадры и предыдущие10команд в [отчёте](reports/oshsky-remote-client-bench-20261202.md). Физическая HMI,45–60мин слышимого mute, холодныйretain, полный indirect-writer аудит, production-цикл и M900G под нагрузкой остаются открытыми. Выездной ZIP и рабочий архив сохранены.


### Новые полные пути

PLC: `C:\Users\user\CodexProjects\pump-station\.worktrees\station002-fault-reset-local-15\_release_private\Ошский_ПускСтоп_2026-12-01\station_4p_oshsky_remote_control_r1h_native.pdw`

HMI: `C:\Users\user\CodexProjects\pump-station\.worktrees\station002-fault-reset-local-15\_release_private\Ошский_ПускСтоп_2026-12-01\pump_station_4p_oshsky_remote_control_r1f_native.skm`

Receiver: `C:\Users\user\AppData\Local\CodexBackups\OshskySelectiveReset\20261201_3bcbede\oshsky_remote_receiver_r5_TEST_ONLY_native.pdw`

[PLC proof](oshsky-remote-client-bench-20261202/r1h-native-proof.json) · [F8](oshsky-remote-client-bench-20261202/remote-r1h-reopened-f8.png) · [HMICompile0/0](oshsky-remote-client-bench-20261202/remote-hmi-f-explicit-compile-output.png) · [ПолныйCompile](oshsky-remote-client-bench-20261202/remote-hmi-f-reopened-whole.png) · [ProductionMainSimulator](oshsky-remote-client-bench-20261202/remote-hmi-f-production-main.png) · [Сервисoffline](oshsky-remote-client-bench-20261202/remote-hmi-f-service-offline.png) · [SCADACompileAll](oshsky-remote-client-bench-20261202/remote-r7-reopened-compile-all.png).


# Ошский — настоящий Client/GSM и изолированный receiver r4, 02.12.2026

## 02.12.2026 — настоящий Client/GSM: 10 команд на изолированном CPU

Продолжение опубликованной базы0fb45fa. Фактический CPU — receiver r4TEST_ONLY (PDW117103байта,SHA256 `4543bc9ffef0f9ef08f37e85e6d2b4da5c9e88e9e35fef9db64fec83aed63a76`), nativeSaveAs/reopen/F8 0/25, загрузка без таблиц; CPU Status2510WORD/free17713/SyntaxOK, затем исполнение только приёмника без Y/D-write/Modbus-команд. PLC r1g production остаётся214623байта/SHA256 `216a119d710c73bf6dc62440b5fe199cc3b35b32fb504fec2b6ebf5f0268becd`, F8 0/25/free4, **не загружен**. HMI r1e физически не загружалась.

Через настоящий native Client (Оператор, сохранённый DPAPI, без публикации секрета) → MasterOPC → Gateway50008/GSM → CPU приняты все10действий: ручные Пуск1–4, Стоп1–4, AUTO Пуск/Стоп. Заявки2001–2009 и2011, выбор/подтверждение поодному, итоговые счётчики14/10. Остальные4выбора:2010/2012 истекли без подтверждения;2013/2014 отказ3 по тестовому допуску ПЧ2/общему ручному Стоп. После снятия guards старое подтверждение не ушло. Неверный режим MANUAL-в-AUTO и AUTO-в-STOP отвергнуты Client без новой записи, heartbeat при проверке двигался. Входы режима/защит синтетические **только в receiver/TEST_ONLY**, не физические переключатели. Фактический RUN приёмником не имитируется; карточки сохраняли RUN0. Силовой RUN AC5900.

Сохранены реальные кадры номера2011 перед подтверждением, AUTO, четырёх адресатов/адресного Стоп и отказов. В отдельной БД oshskyjointbenchnov прочитаны сообщения выбора, номера, подтверждения, исхода с текстовым именем Оператора; nativeполеuid у системного AddMessage=-1. Рабочий архив полностью прежний:206650trends/268events, fingerprint `12aadc271f8927adfd8894ee8b9b2eddb3e5af23140e303479e8ebc370c0ae45`. Выездной ZIP также прежний:SHA256 `353edbed810a4306b82b6261a24122ca771153152e000bc91ce73749bca5402a`. DirectCOM28 после освобождения nativeOnline: WY0=0,D3605=D3606=0; общий Stop AUTO в приёмнике меняет только тестовый R3771.

При заявке2010 Client отказал «У этого сеанса нет ожидающего подтверждения», PLC позже выдал timeout4. Автоматического повтора не было. Для нового контролируемого выбора2011 дождались номера **в Client**, подтверждение принято; точная причина раннего отказа2010 не установлена. Этот эпизод не скрыт успешным повторным опытом. Вспомогательный наблюдатель позже остановился на Move-Item существующего JSON; исправлен отдельный TEST_ONLY-helper, чтение требует свежей полной записи, результаты после остановки не засчитывались. Production-скрипты ради этих опытов не ослаблялись.

Native OPC117 создан через SaveAs/независимое открытие: `C:\ProgramData\InSAT\MasterOPC Universal Modbus Server\SERVERCFG\oshsky_remote_control_117_native.mbp`, SHA256 `264ea947309fe7d4d82615675b44858956e5141a69d8419e4d441f62243b8375`; исходные107тегов совпали. После смены профиля повторился Gateway stale-client без живого TCP-клиента; при отсутствии других Main-клиентов сессияMain7058 штатно возвращена тем жеPID13800, collector6816 сохранён. Новый117 дал120/120GOOD, heartbeat4262→4323, медиана6.574с/max7.944с. Сейчас nativeTEST-проект штатно остановлен, Client закрыт, свой observer остановлен; OPC107 на том же r4 CPU выполняет сравнительный read-only замер. Не включать productionSCADA/рабочий архив на этом CPU. Следующий шаг — закончить сравнение и вернуть TEST-профиль/контекст, затем оставшиеся проверки. Внешние TopMost-флаги собственных Editor/WinPro возвращены; пользовательские PID7228/11472 не тронуты.

[Отчёт, пути и реальные доказательства](reports/oshsky-remote-client-bench-20261202.md).

## Native файлы

- PLC r1g: `C:\Users\user\CodexProjects\pump-station\.worktrees\station002-fault-reset-local-15\_release_private\Ошский_ПускСтоп_2026-12-01\station_4p_oshsky_remote_control_r1g_native.pdw`
- HMI r1e: `C:\Users\user\CodexProjects\pump-station\.worktrees\station002-fault-reset-local-15\_release_private\Ошский_ПускСтоп_2026-12-01\pump_station_4p_oshsky_remote_control_r1e_native.skm`;5637736байт,SHA256 `bbf4a11d27172a80207502d9732051483c97fc6ecc12a99a25cf4a7fca44f150`, ScriptCompile0/0обеихцелей, полныйCompile/reopen/Simulator1024×600.
- SCADA production: `C:\Users\user\Documents\Simple-Scada 2\Projects\oshsky_remote_control_r6_native`; nativeSaveAs/reopen/CompileAll, program.exs753354байта/SHA256 `50144ef1086db380a70acdc5ce9d9a7dc77b7985712b648024018ef20649948c`.
- SCADA TEST_ONLY: `C:\Users\user\Documents\Simple-Scada 2\Projects\z_oshsky_remote_r6_native_TEST_ONLY`; дополнительный guardBench21571, отдельная БД; program.exsSHA256 `214f13f8ffccca5e04d8ab7dd0fc80087d7eeb42c8920cb9787914c4ca921e2c`.
- Receiver r4: `C:\Users\user\AppData\Local\CodexBackups\OshskySelectiveReset\20261201_3bcbede\oshsky_remote_receiver_r4_TEST_ONLY_native.pdw`; не рабочая прошивка шкафа.

## Сквозные действия

| Действие | Номер | Результат |
|---|---:|---|
| Пуск ПЧ1 | 2001 | принято один раз |
| Пуск ПЧ2 | 2002 | принято один раз |
| Пуск ПЧ3 | 2003 | принято один раз |
| Пуск ПЧ4 | 2004 | принято один раз |
| Стоп ПЧ1 | 2005 | принято один раз |
| Стоп ПЧ2 | 2006 | принято один раз |
| Стоп ПЧ3 | 2007 | принято один раз |
| Стоп ПЧ4 | 2008 | принято один раз |
| Пуск AUTO | 2009 | принято один раз |
| Стоп AUTO | 2011 | принято один раз |

[Счётчики и четыре независимых требования](oshsky-remote-client-bench-20261202/client-ten-command-proof.json) · [Загрузка receiver](oshsky-remote-client-bench-20261202/receiver-r4-loaded-proof.json) · [Прямые чтения](oshsky-remote-client-bench-20261202/remote-r4-direct-modes-offline.json).

[Все четыре Пуск](oshsky-remote-client-bench-20261202/remote-client-action-14.png) · [Адресный Стоп1](oshsky-remote-client-bench-20261202/remote-client-action-21.png) · [Номер AUTO перед подтверждением](oshsky-remote-client-bench-20261202/remote-client-pending-2.png) · [Стоп AUTO принят](oshsky-remote-client-bench-20261202/remote-client-action-2.png) · [Неверный режим](oshsky-remote-client-bench-20261202/remote-client-wrong-mode.png) · [Запрет ПЧ2](oshsky-remote-client-bench-20261202/remote-client-guard-cancelled.png) · [Общий ручной Стоп](oshsky-remote-client-bench-20261202/remote-client-common-stop-block.png) · [Режим STOP](oshsky-remote-client-bench-20261202/remote-client-physical-stop.png).

Кадры сняты с настоящего Client1366×768; нулевые показания и logical demands — данные TEST_ONLY-приёмника. Это не работа физических ПЧ.

## Остаток

Нужны сопоставимые интервалы OPC107/117 и production-цикл PLC; полный аудит непрямых писателей, холодная retentive-проверка D, физическая HMI/сброс адресатов/мьют45–60мин, новый разрыв и возврат GSM с незавершённой командой, чужой Client/перезапуск, возврат согласованной production-пары. Точная причина отказа2010 открыта; не объявлять её установленной по одному успешному следующему номеру. Четыре M900G под нагрузкой и штатные выдержки — полевая приёмка. До приёмки новых команд выездной комплект не заменять.
