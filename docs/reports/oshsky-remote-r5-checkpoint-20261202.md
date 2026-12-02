# Ошский: промежуточный результат 02.12.2026

Среда HOME-PC\user, Windows. Проверено самим локальным Codex на базе b54bc261e42ce1e8cc98729013af00306f3448e1; 661c124 входит в HEAD. Ветка codex/telemetry-r19-local-20261117, публикация в codex/project-handoff-2026-10-31. Приёмка не закрыта.

## Сохранённые production-кандидаты

PLC: C:\Users\user\CodexProjects\pump-station\.worktrees\station002-fault-reset-local-15\_release_private\Ошский_ПускСтоп_2026-12-01\station_4p_oshsky_remote_control_r1h_native.pdw

214636 байт, SHA256 22c83a91e69c62eabb1241504535318a2bda038f0e73c6520c4b0bacc8832796.
SaveAs, независимое открытие, F8: 0 ошибок / 25 предупреждений; 20219 занято / 4 свободно WORD. Сохранённый байткод PASS. В CPU не загружен.

HMI: C:\Users\user\CodexProjects\pump-station\.worktrees\station002-fault-reset-local-15\_release_private\Ошский_ПускСтоп_2026-12-01\pump_station_4p_oshsky_remote_control_r1f_native.skm

5637570 байт, SHA256 1cd44582566411627aed6ad2bcd4bb6f799299b76b84768f10885f25b5b0f85a.
SaveAs/reopen, Script Compile оба target 0/0, полный Compile PASS, настоящий Offline Simulator1024×600. Физически не загружена.

SCADA: C:\Users\user\Documents\Simple-Scada 2\Projects\oshsky_remote_control_r7_native

Project.spr SHA256 35647a517ca0db62b69ff19b994d325eeb40b44fe0b52e1adf136623c7774d82.
program.exs758461байт, SHA256 a3f04cf82c348cac2c888f4e1e2b1aeab24deefb4a0c0a23aa19ea4b859fb80c.
Native SaveAs/reopen/CompileAll PASS. Production не активирована.

## CPU и Online

FBs-32MC V4.89, Q5C147C00143, COM28 / 9600 / 7E1 / station1.
Перед сменой программы штатный Backup Complete всех восьми областей:
C:\Users\user\AppData\Local\CodexBackups\OshskySelectiveReset\20261201_3bcbede\before-r5\actual_cpu_r4_before_r5.fsb
21549байт, SHA256 68d777c194a853c16d1d1382ca2c3c742872d8d2a2e209844bcc242bae12e6c2. Старый r2 backup сохранён.

Загружен только неисполнительный receiver:
C:\Users\user\AppData\Local\CodexBackups\OshskySelectiveReset\20261201_3bcbede\oshsky_remote_receiver_r5_TEST_ONLY_native.pdw
117116байт, SHA256 868f56ce961acfa3448a4296fbefc585a98b5ec23c9977571c840f383bb514e4.
F8 0/25; после загрузки SyntaxOK,2513used/17710free. Таблицы не записывались. Затем RUN только приёмника без Y/D-write/Modbus worker. Силового RUN AC590 не было.

03:15:25.297→03:15:28.821 МСК: R2840 и R3648 285→288, R3642=27432,R3839=21572,WY0=0,D3605=D3606=0.
WinPro9612/HWND2232682, проект receiver r5; сейчас OFFLINE, COM28 свободен. Глобальный поиск окна не используется. Пользовательские PID7228/11472 сохранены.

## OPC и Client

Ручной Open начал выдавать «Ошибка загрузки конфигурации» даже для неизменённых107/128; ZIP CRC и SHA совпали. Клавиатурный ввод пути не помог. При новом запуске MasterOPC тот же117r2 загрузился из стартового профиля. Повреждение файлов не установлено; внутренняя причина ручного Open открыта.

Startup-pointer сохранён отдельно; при остановленном процессе изменено только имя выбранного TEST_ONLY-профиля. Через новый запуск128r2 загружен, затем штатный SaveAs:
C:\ProgramData\InSAT\MasterOPC Universal Modbus Server\SERVERCFG\oshsky_remote_bench_128_r2_native_TEST_ONLY.mbp
SHA256 a03f17ee92e72616a1c03f7f20c34835e093e84ada9ca6e58dd75de2752cf685.
Независимый запуск именно последнего SaveAs ещё нужен.

Gateway stale-client восстановлен штатным Stop/Start Main при отсутствии других Main-клиентов. Gateway13800 и collector6816 сохранены; collector не перезапускался. MasterOPC10904 runtime128r2 TEST_ONLY, TCP50008 установлен. На117r2 все40выборок GOOD, R3648 2293→2307, версия27432. Частота опроса и таймауты не менялись.

TEST SCADA r7 действительно запускалась02:21:42; pure native heartbeat self-test PASS прочитан из отдельной БД oshskyjointbenchnov.

Новые реальные Client→OPC→GSM→CPU27432:
- Пуск1–4,2001–2004 PASS, локальные приёмники0000→1111.
- Стоп1, новая2006 PASS,1111→0111.
- Стоп2005/2007: timeout4, ConfirmCount не изменился. В журнале выбор/ожидание/таймаут, записи подтверждения нет. Причина не установлена; увеличение длительности клика не устранило повтор. Автоповторов не было.
- Стоп2–4 и AUTO27432 ещё не засчитаны. Прежние10команд27431 не выдаются за новый прогон.

Подготовлена отдельная oshsky_remote_r7a_trace_native_TEST_ONLY: только отметки входа Confirm и причин RemoteForget/RemoteTell, guards/команды сохранены. Native CompileAll green, SaveAs; program.exs768063байта,SHA256 59045b6e5fc4ef69c52f80f006e11de92770c5c9ad7380d5f6440e05d38fb047. Запуск/диагностический опыт ещё не подтверждены. Основная r7 без диагностики сохранена.

## Остаток и изоляция

Следом: диагностировать Confirm, исправить установленную причину; Стоп2–4/AUTO27432, freeze своего heartbeat при движении общего, запрет и возврат без повторов, независимый запуск128r2. Затем indirect-writer аудит, cold retain, production цикл, физическая HMI/кнопки/mute45–60мин/M900G под нагрузкой. Не заменять физические проверки моделированием.

Рабочий архив на синтетическом CPU не включался. Выездной комплект и исходники сохранены. Полные native/дампы приватны. TEST_ONLY observer11728 пишет только BenchMode/BenchGuard при свежем21572/27432; перед production загрузкой остановить его и TEST Server.

Окна checkpoint: WinPro9612r5 OFFLINE; HMI8044r1f и Simulator11116 свёрнуты; Editor11924 trace TEST_ONLY/Server8464; MasterOPC10904/Gateway13800/collector6816. Запуск диагностического Client ещё не подтверждён. Старые собственные редакторы кандидатов закрыты, пользовательские сохранены.

[Доказательства и реальные кадры](oshsky-remote-r5-checkpoint-20261202/). [Предыдущие Compile/Simulator и27431](oshsky-remote-client-bench-20261202.md).
