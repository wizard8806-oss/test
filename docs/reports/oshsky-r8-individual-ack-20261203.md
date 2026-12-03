# Ошский r8 — индивидуальное квитирование, 03.12.2026

Среда: HOME-PC/user, Windows, native Simple-Scada 2.6.15 Editor/Client и MySQL.
Проверенная база Git 8b027a3; upstream задача492b289, ветка codex/project-handoff-2026-10-31.

Отдельная native копия:
C:\\Users\\user\\Documents\\Simple-Scada 2\\Projects\\oshsky_r8_ack_native_TEST_ONLY

Production r8 не менялась. В копии только TEST-БД oshskyjointbenchnov,
OPC Servers.ssr RO=true, SHA efd91d5df93359c3320c72e185941247688b9ffad8fe3a5af196a9ed675a15fc.
Добавлены внутренние переменные127/128 и два штатных сообщения группы5/ID0,1.
Тестовый timer держит только эти внутренние Value=1.0. Внешние значения не подменяются.

Native CompileAll прошла после исправления тестового AsFloat(read-only) на Value.
SaveAs и повторное открытие с диска выполнены.
Первый debug запуск с ошибочным рабочим каталогом Editor дал Windows Code2;
Editor закрыт штатным диалогом, вновь запущен из установленного каталога.
Повторный debug Client запущен и авторизован штатным Оператором; пароль не выводился.

До проверки обе записи активны, uid=-1, r/c=NULL.
Одно нажатие строкового «подтвердить» у A:
03.12.2026 12:55:50.971, uid=0/Оператор, gid5/mid0.
У B gid5/mid1 uid=-1, c=NULL. У обеих r=NULL.
После подтверждения native «Активные сообщения» показывает обе строки;
у A указаны время и Оператор, у B подтверждение отсутствует.
AckAll не применялось. Подтверждение не снимает активное состояние.

Доказательства:
[до](assets/oshsky-final-software-acceptance-20261203/ack-unconfirmed-toolbar.png),
[активные после](assets/oshsky-final-software-acceptance-20261203/ack-active-after.png),
[SQL до](assets/oshsky-final-software-acceptance-20261203/ack-before.tsv),
[SQL после](assets/oshsky-final-software-acceptance-20261203/ack-after.tsv),
[Compile](assets/oshsky-final-software-acceptance-20261203/ack-compile-result.png).

Команд ПЛК нет: соединение копии RO, действия только над внутренними сообщениями,
сценарий не пишет внешние переменные. Рабочий архив не использовался.
Пункт2 нулевого reconcile на полной r1k этим тестом не проверен.
