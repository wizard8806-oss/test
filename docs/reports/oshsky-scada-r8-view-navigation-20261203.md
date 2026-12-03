# Ошский: SCADA r8 — точечный доступ к графикам и журналу

03.12.2026, HOME-PC\user, Windows, MSK. Проверенная база4257a5d85dd367eca938b5bf5c8950dfdbc6af0b, веткаcodex/telemetry-r19-local-20261117; публикация в codex/project-handoff-2026-10-31. Отдельное продолжение [реального исправления опроса PLC r1k](oshsky-production-r1j-r1f-20261203.md). Пользователь недоступен для осмотра, физическую HMI не объявляем принятой.

## Что подтверждено и исправлено

Первый прогон не доказал клики периода Main и выбор группыПЧ4. Повтор с устойчивым управлением GUI открыл все восемь отдельных групп частоты/токаПЧ1–4 с Main без изменения проекта. Период1→6→24ч сохранил выбранный ПЧ4. Неизвестные ПЧ2–4 дали пустой график/прочерки, ПЧ1 дал0.0 с реальными разрывами тестового архива. Автоматизированный короткий клик сам по себе не доказывает ошибку production.

Отдельная причина кнопок страницы «Графики» и страницы «Аварии»: они наследовали права Оператора «Только чтение», подавляющие OnClick. Это подтверждено native Editor и исходной сериализацией. У команд Пуск/Стоп и сброса **уже есть индивидуальные права Оператора**: их нельзя объявлять заблокированными только по правам страницы. Первоначальное предположение о необходимости разрешить всю страницу команд отвергнуто.

В r8 изменены только семь объектов: UiTrendsAll1/6/24 и UiMessages0/1/2/3. Применена штатная сериализация индивидуального ACL Custom → Operator ID0 → Read/write, ранее проверенная для команд. На этих объектах обработчики содержат только открытие штатных графиков/журналов. Перед изменением helper проверяет точные callback-строки и отказывает при подмене на команду. Новых прав страниц/пользователей, новых скриптов и изменений guards нет.

Pages.spg в native r8 **в точности** равен исходному r7 после этих семи вставок, +63байта. Все прежние16 command/reset ACL сохранены. Scripts.ssc, Servers.ssr, Variables.svr, Groups.seg, Trends.str, Windows.swn, Messages.smg/smgr побайтно совпали с r7. Project.spr отличается только именем проекта и штатным8байтовым заголовком сохранения; весь операторский record/хеш пароля/права страниц совпали. Скомпилированный EXS пересоздан native-компилятором, его побайтовой идентичности не заявляем.

## Native и настоящий Client

Полный проект:
C:\Users\user\Documents\Simple-Scada 2\Projects\oshsky_remote_control_r8_native

Project.spr:1682байта/SHA256 894e01280e945bb6da0c5f4ec39941b6697f389547c5757233aba472c6b82585.
Pages.spg:66540байт/SHA256 3f385278ef8e8e3a2e9e360320a090215efd113c4d35e31f98f141c1fc15bf3b.
Scripts.ssc SHA256 33f74dcc99727a44d5154388a91bbc064d3a406d8b4b3e86e355f44cb66e3380.
Compiled program.exs:758461байт/SHA256 eee9452462a899dc06bca18e757b37bca2b73fc3c31ce90086c647726b0be642.

Штатный **Compile All: зелёное «Компиляция завершена!»**, Save As и независимое открытие с диска PID5868/HWND922310. Productionr8 не активировали. Productionr7/историю сохранили.

Настоящий Client/Оператор проверен на отдельной oshsky_r8_navigation_rights_TEST_ONLY: connection ReadOnly=true/SHAefd91d5df93359c3320c72e185941247688b9ffad8fe3a5af196a9ed675a15fc; только БДoshskyjointbenchnov. Все семь исправленных кнопок реально открыли назначенные viewer/разделы; периоды1/6/24 подтверждены временной осью, четыре раздела журнала — выделением группы. Пуск/Стоп/Apply/сброс не нажимались. В тестовом журнале нет ожидающих подтверждения сообщений; **квитирование остаётся непроверенным**, фиктивную аварию в рабочий архив не создавали.

Код, схемы и переменные тестовой копии равны production; отличаются лишь RO-подключение/тестоваяБД/баннер. 3 новых unit-теста PASS: точный список семи ACL, отказ подменённого command-callback, дубликата/пропуска/неизвестной политики; повторный patch идемпотентен.

Gateway13800/OPC8916/collector6816 не перезапускались. Второй монитор полностью доступен. После сохранения закрыты свои промежуточные SCADA Editor/Client; TEST-модуль штатно остановлен. Остались собственные SKTool8044/Simulator10932; пользовательские11472/7228 сохранены.

## Осталось физически

HMI↔ПЛК/слышимый mute45–60мин, физический местныйAUTO/полные выдержки, четыре M900G под нагрузкой и сброс при работе остальных; новый опыт RUN/RESET не выполнялся. Стендовая программа остаётся полной r1k/станцияSTOP/выходы0. Комплектr8 — отдельный кандидат, выездной01.12 и первый кандидатr7 сохранены.

## Реальные снимки

- [navigation-r8-charts-period1-real.png](assets/oshsky-scada-r8-navigation-20261203/navigation-r8-charts-period1-real.png)
- [navigation-r8-charts-period6-real.png](assets/oshsky-scada-r8-navigation-20261203/navigation-r8-charts-period6-real.png)
- [navigation-r8-charts-period24-real.png](assets/oshsky-scada-r8-navigation-20261203/navigation-r8-charts-period24-real.png)
- [navigation-r8-alarms-all-messages-real.png](assets/oshsky-scada-r8-navigation-20261203/navigation-r8-alarms-all-messages-real.png)
- [navigation-r8-alarms-active-real.png](assets/oshsky-scada-r8-navigation-20261203/navigation-r8-alarms-active-real.png)
- [navigation-r8-alarms-unconfirmed-real.png](assets/oshsky-scada-r8-navigation-20261203/navigation-r8-alarms-unconfirmed-real.png)
- [navigation-r8-alarms-actions-real.png](assets/oshsky-scada-r8-navigation-20261203/navigation-r8-alarms-actions-real.png)
- [navigation-r8-compile-all-settled.png](assets/oshsky-scada-r8-navigation-20261203/navigation-r8-compile-all-settled.png)
- [navigation-r8-independent-reopen-main.png](assets/oshsky-scada-r8-navigation-20261203/navigation-r8-independent-reopen-main.png)
- [navigation-period1-held-client.png](assets/oshsky-scada-r8-navigation-20261203/navigation-period1-held-client.png)
- [navigation-pump1-frequency-from-main.png](assets/oshsky-scada-r8-navigation-20261203/navigation-pump1-frequency-from-main.png)
- [navigation-pump2-frequency-from-main.png](assets/oshsky-scada-r8-navigation-20261203/navigation-pump2-frequency-from-main.png)
- [navigation-pump3-frequency-from-main.png](assets/oshsky-scada-r8-navigation-20261203/navigation-pump3-frequency-from-main.png)
- [navigation-pump4-frequency-from-main.png](assets/oshsky-scada-r8-navigation-20261203/navigation-pump4-frequency-from-main.png)
- [navigation-pump1-current-from-main-verified.png](assets/oshsky-scada-r8-navigation-20261203/navigation-pump1-current-from-main-verified.png)
- [navigation-pump2-current-from-main.png](assets/oshsky-scada-r8-navigation-20261203/navigation-pump2-current-from-main.png)
- [navigation-pump3-current-from-main.png](assets/oshsky-scada-r8-navigation-20261203/navigation-pump3-current-from-main.png)
- [navigation-pump4-current-from-main.png](assets/oshsky-scada-r8-navigation-20261203/navigation-pump4-current-from-main.png)
- [navigation-pump4-period6-retained.png](assets/oshsky-scada-r8-navigation-20261203/navigation-pump4-period6-retained.png)
- [navigation-pump4-period24-retained.png](assets/oshsky-scada-r8-navigation-20261203/navigation-pump4-period24-retained.png)

[Точное сравнение native и результаты](assets/oshsky-scada-r8-navigation-20261203/r8-native-navigation-proof.json).

Поведение RO и событий сверено с [официальным руководством](https://simple-scada.com/help/manual/newusergroup.html) и [общими свойствами компонентов](https://simple-scada.com/help/manual/general-properties.html); факт исправления подтверждён локальным Client, а не ссылкой на документацию.

## Итоговый комплект

C:\Users\user\Desktop\Ошский_4насоса_Кандидат_r1k_r1f_r8_2026-12-03

ZIP: C:\Users\user\Desktop\Ошский_4насоса_Кандидат_r1k_r1f_r8_2026-12-03.zip

6012924 байт/SHA256 cf3eaa3f83bc3809504c017cfbdf76258cfb2d6ccbc7d097005cd6ae6c345b44. 98 файлов,5 внешних ссылок/шрифт/PLC/HMI/SCADAr8/OPC/двеBENCH_ONLYall8/документы. Missing0, ZIP CRC/хеши содержимого/независимая распаковкаPASS. Исходный выезднойZIP01.12 заново прочитан и SHA совпал; первый кандидатr7 тоже сохранён. Папка открыта в Проводнике.

Финальный read-only COM28 после всех SCADA-проверок06:43:22–06:43:28: own-sequence2928→2929→2930, quality1, код0/ток0, heartbeat24608→24613, R3640/41=0/D3605/6=0, CPUC001, stationSTOP/WY0=0. Полная r1k продолжает опрос спустя почти три часа после чистой загрузки.
