# Ошский — native HMI r1g, 03.12.2026

Принято обновление handoff1f48a0b, объединено и опубликовано24b518e.
Источник r1f SHA e025e0313f8fe26c278778d410fb55aaeba0af9d64dc0eada3b84d39420f1971 сохранён.

Итог:
C:\\Users\\user\\CodexProjects\\pump-station\\.worktrees\\station002-fault-reset-local-15\\_release_private\\Ошский_ПускСтоп_2026-12-03\\pump_station_4p_oshsky_remote_control_r1g_native.skm

5638427 байт; SHA256 9c4cdd6f75cd86429f59d25e3121181a98044e1c97db7535d2d977c583ac85d4.

Main Screen1/MD40176/LW800, state3: «Есть авария. Звук отключён».
В сохранённом объекте изменены ровно свойства169/172/175/178/181.
Остальные его свойства и оба зеркала макросов совпадают с r1f.
Логика mute, команды, передачи reset не менялись.

Первый кандидат helper получил native Data is Error и НЕ загружался.
Установленная причина: после удлинения QString не перенесён абсолютный каталог.
Helper исправлен через проверенный replace_records с обратной проверкой;
добавлен тест указателей/EOF. Все4 unit-теста PASS.
Исправленный кандидат открылся в SKTool7.1.0.80.
Native SaveAs/reopen, Script Compile и полный Compile PASS.
Offline Simulator1024x600 запущен: без PLC неизвестные данные/неверная карта,
не подменялись в production. Изолированный Simulator закрыт после проверки.

Физическая USB загрузка: native определил SK-102CE, 100%, Download/Update completed.
Выполнен один заранее обозначенный штатный restart через OK.
Пользователь подтвердил видимую полную правильную подпись после mute и возврата Main.
Фото физической панели не получено; не выдавать screenshot Simulator за него.
[Загрузка](assets/oshsky-r1g-caption-20261203/usb-download-completed.png),
[Script Compile](assets/oshsky-r1g-caption-20261203/script-compile.png),
[полный Compile](assets/oshsky-r1g-caption-20261203/full-compile.png),
[Offline Simulator](assets/oshsky-r1g-caption-20261203/offline-simulator.png).

Пользователь подтвердил весь предшествующий час без возврата звука.
Звук после загрузки возник при штатном restart, самопроизвольным rearm не считается.
Повторная история USB ради того же доказательства не читалась.
ПЛК r1k не перезагружался, SCADA production r8/OPC117r2/Gateway/collector сохранены.
Новая r1g ещё не добавлялась в прежний проверенный комплект; комплект не перезаписывался.
Следующий шаг: живое управление по обновлённой задаче, первая физическая выборка ПЧ1
на HMI запрошена у пользователя; подтверждение пока не выполнялось.
