> Дополнение06:30: проверены восемь групп/периоды Main, в отдельной native SCADA r8 исправлены семь кнопок просмотра; [результат и новые снимки](oshsky-scada-r8-view-navigation-20261203.md). Ниже — исходный checkpoint PLC/HMI и первичной проверки Client.

# Ошский: восстановлен опрос в полной PLC r1k

03.12.2026, HOME-PC\user, Windows, MSK. Проверенная Git-база1eff4ebee5f9759c038f42865b2c05bab84066a5; ветка codex/telemetry-r19-local-20261117. Это база проверки, не SHA следующей публикации. Пользователь поручил продолжать без физического осмотра стенда.

## Причина и исправление

Сервис адресного сброса r1j выдавал Abort M1827 на общий Port3 без активного запроса: R3781=0, выбранного ПЧ нет, R3825=0. Сеть65.CSR110 вычисляла причины без ограничения фазой;65.CSR111 передавала Abort в FUN150 даже при EN M1826=0/ACT M1828=0, прерывая штатный master.

Единственное изменение r1k: AND R3781=3 перед OUT M1827. Фаза3 включает принятый/ожидающий и выполняемый сброс; все прежние причины прерывания сохранены, включая queued ACT=0. Остальные2815 сетей, девять master-таблиц и записываемые адреса/ширины/операции совпали. Смещение OUT выросло на четыре слова. Native SaveAs меняет сериализацию: полной побайтовой идентичности payload не заявляем.

Изолированные FC03 и master-only установили доступность линии без RUN. Очистка D300 не понадобилась. Пробный AND-ACT в трёх прежних Abort обмен не восстановил и в r1k не вошёл. Полные дампы и пробы приватные.

## Реальный ПЛК

FBs-32MC V4.89/Q5C147C00143, COM28/9600/7E1, станция1. SaveAs, независимое открытие, F8: **0 ошибок/25 прежних W85,20219 WORD занято/4 свободно**. Повторный Online с финалом без mismatch.

Перед опытами сохранена actual r1j all8:56567 байт/SHA2ca44e841f7f4cfbe083d9adfc16d962576980e40da0c70ea8e3128eeb46b1a7. После опытов восстановлены программа и все восемь областей данных; затем финальная r1k загружена отдельно **без Table Data**. Тестовые входы не оставлены.

На полной программе03:11:20–03:11:37 own-sequence2→7. После восстановления данных/финальной загрузки03:45:32–03:45:37: R3624=2→4, R3616=1, R2510=1, R3612=0, R2504=0; R2840/R3648=13931→13936. Карта32/27110, remote27432/reset27429; R3839=0,D3605/6=0,R3640/41=0,R3808=3/R3818=7. WX0=226,WY0=0,R4139=C001. Сырые scan62/max65; сопоставимого измерения быстродействия при одинаковых условиях нет.

05:15:34–05:15:39: sequence1482→1483→1484, качество1, код0, ток0, станцияSTOP,WY0=0. Это свежие завершения, не старый WR.

Финальный PDW:
C:\Users\user\CodexProjects\pump-station\.worktrees\station002-fault-reset-local-15\_release_private\Ошский_ПускСтоп_2026-12-03\station_4p_oshsky_remote_control_r1k_native.pdw

214614 байт; SHA256 d356e818c65bd11b7d8834953a2518ee2935eed45d681a05b9528f223d02f67e.

Финальная all8 Backup Complete: %LOCALAPPDATA%\CodexBackups\OshskySelectiveReset\20261203_read_only_poll_discrimination\final_r1k_clean_all8.fsb.
56607 байт/SHA5ef3d27ded68a9cce759f18e4b9b38efbdf205125ee110bcac92a730538cd46a. Стендовые данные в шкаф не восстанавливать без отдельной сверки.

## HMI

Финальный файл:
C:\Users\user\CodexProjects\pump-station\.worktrees\station002-fault-reset-local-15\_release_private\Ошский_ПускСтоп_2026-12-03\pump_station_4p_oshsky_remote_control_r1f_native.skm

5638514 байт; SHA256 e025e0313f8fe26c278778d410fb55aaeba0af9d64dc0eada3b84d39420f1971.
Штатные Script Compile HMI0/0 и local0/0, полная генерация проекта/Offline Simulator1024×600, Save и независимое повторное открытие выполнены.

Это новая сериализация исходной r1f01.12:5637570/SHA1cd44582566411627aed6ad2bcd4bb6f799299b76b84768f10885f25b5b0f85a. Все свойства25 страниц/2244 объектов и оба зеркала C совпали; reset-transfer WORDcounts1/1. Шесть raw-блоков вспомогательной сериализации отличаются.

Физическая SK-102CE ранее получила исходную1cd через USB: Update Successful100%, без Forced Firmware Update. Старый проект сохранён; независимый USB-readback5634944/SHA72e6f5b8d16f8f834ce463c45b106fe71725fb76882921b676979546648a2398. Макросы/свойства совпали кроме130 штатно переведённых путей ресурсов; два raw-хвоста отличаются. Финальную e025 повторно не загружали.

Simulator без ПЛК показывает неизвестность/неверную карту/блокировки. Реальная карта ПЛК32 достоверна. Обмен физической HMI↔ПЛК и слышимый mute не подтверждены: Port0 занят программатором, пользователь сейчас осмотреть не может. Новых RUN/RESET в этой диагностике не отправляли.

## OPC / GSM / настоящий Client

Gateway13800/MasterOPC8916/collector6816 сохранены. OPC117r2:10422 байта/SHA4aef513d840d71810316e474453f482c5ad3ad8974a13f000d753da1ede43400;117codex/213всего, безTEST, прежние пятьRW2100/3792/3793/3640/3641.

Существующий OPC cache03:51:00–09: все14 теговGOOD192/error0, RemoteAlive14258→14264, PlcAlive14256→14263, FaultSequence91→93, OwnFresh1, код0/ток0. Возраст отдельных OPC-меток до7с; все0–2с не заявляем. Второй GSM-master не создавался. Ранее при смене профиля потребовался scoped Main Stop/Start того же Gateway; collector не перезапускался. Финальная проверка r1k прошла без перезапуска служб.

Авторизованный настоящий Client на отдельной READ_ONLY-копии показал STOP/свежесть1–3с, ПЧ1 Остановлен/0.0Гц/0.0А/код0. ПЧ2–4 Нет данных/прочерки. Наработка0.0 независимо от частоты ПЧ; давление неизвестно без датчика. Пуск/Стоп/Apply не нажимались.

Копия C:\Users\user\Documents\Simple-Scada 2\Projects\oshsky_r7c_full_readonly_native_TEST_ONLY прошла native CompileAll/SaveAs/reopen. Servers.ssr SHAefd91d5df93359c3320c72e185941247688b9ffad8fe3a5af196a9ed675a15fc, ReadOnly=true; только БДoshskyjointbenchnov. Productionr7/архив не переключались. Project.spr SHA35647a517ca0db62b69ff19b994d325eeb40b44fe0b52e1adf136623c7774d82; compiledSHAa3f04cf82c348cac2c888f4e1e2b1aeab24deefb4a0c0a23aa19ea4b859fb80c сохранены.

Второй монитор доступен полностью: Editor1740/HWND4658090,1366,0–3286,1080; полный снимок/чтение/точные клики, перенос не понадобился. Таймаут ожидания авторизации устранён штатным входом через приватный DPAPI; это не отказ GSM.

Штатный viewer через верхний правый значок открыт: SP4.1/частотаПЧ1=0. Разрыв04:15–04:21 связан с авторизацией/деактивацией тестового модуля в отдельном архиве, не с новым отключением модема. Список восьми групп частота/токПЧ1–4 виден; переключение конкретной группыПЧ4 не подтверждено. Кнопки периода/«Все сообщения» получили фокус, но viewer/журнал не открыли. Причина не установлена; доставку этих OnClick и квитирование не считать пройденными.

## Модели и оставшиеся проверки

9 unit-тестов PASS: READ_ONLY-probe и144 комбинации phase/cause. На финальном PDW PASS модель bytecode local STOP→AUTO/таймер/защиты/retain/no-drive-write и сериализованные команды/четыре адресата/STOP-priority/expiry/boot/counter. Это не новые аппаратные команды.

Открыты: HMI↔ПЛК/mute45–60мин; физический селектор AUTO/полные выдержки; группы/периоды/журнал/квитирование Client; сопоставимые интервалы всех четырёх приводов; M900G под нагрузкой и сброс при работе остальных. Реальные RUN/STOP/RESET и холодный STOP описаны предыдущими отчётами, не повторялись.

Промежуточные WinPro, READ_ONLY Editor/Client закрыты после сохранения, TEST-модуль остановлен штатной кнопкой. Оставлены **SKTool8044 с итоговойr1f и один Simulator10932/HWND3413734**; Gateway/OPC/collector работают. Пользовательские SKTool11472 и WinPro7228 сохранены.

Прежний выездной ZIP01.12/SHA353edbed810a4306b82b6261a24122ca771153152e000bc91ce73749bca5402a сохранён отдельно. Новый комплект — кандидат с открытой полевой приёмкой.

## Доказательства

- [final-r1k-independent-reopen-f8.png](assets/oshsky-production-r1j-r1f-20261203/final-r1k-independent-reopen-f8.png)
- [final-r1k-clean-data-online-matched.png](assets/oshsky-production-r1j-r1f-20261203/final-r1k-clean-data-online-matched.png)
- [final-r1k-clean-all8-backup-complete.png](assets/oshsky-production-r1j-r1f-20261203/final-r1k-clean-all8-backup-complete.png)
- [final-hmi-script-compile-result.png](assets/oshsky-production-r1j-r1f-20261203/final-hmi-script-compile-result.png)
- [final-r1f-reopened-production-simulator-1024x600.png](assets/oshsky-production-r1j-r1f-20261203/final-r1f-reopened-production-simulator-1024x600.png)
- [final-client-live-station.png](assets/oshsky-production-r1j-r1f-20261203/final-client-live-station.png)
- [final-client-live-remote-readonly.png](assets/oshsky-production-r1j-r1f-20261203/final-client-live-remote-readonly.png)
- [final-client-native-trend-toolbar.png](assets/oshsky-production-r1j-r1f-20261203/final-client-native-trend-toolbar.png)
- [final-client-native-trend-groups.png](assets/oshsky-production-r1j-r1f-20261203/final-client-native-trend-groups.png)

Выбранные регистры и сравнения приложены рядом; native/конфигурации/секреты/полные дампы в Git не публикуются.

## Отдельный комплект кандидата

C:\Users\user\Desktop\Ошский_4насоса_Кандидат_r1k_r1f_2026-12-03

ZIP: C:\Users\user\Desktop\Ошский_4насоса_Кандидат_r1k_r1f_2026-12-03.zip

5191334 байт, SHA256 10d4cdc8adfa392195dddf021dd14afdaf75fb586f75dac667b21278c9739913. 74 файла: PLC/HMI, весь сохранённый SCADAr7, OPC117r2,5 внешних изображений, шрифт, две BENCH_ONLY all8, документы/снимки/manifest/dependencies/SHA256SUMS/README. TEST_ONLY native не включены. Все5 внешних зависимостей найдены. CRC ZIP, побайтовые SHA ZIP↔папка и независимой распаковки PASS. Абсолютные пути SKM сохранены; открытие на другом ПК не проверено. Папка открыта в Проводнике. Старый выездной ZIP не заменён.
