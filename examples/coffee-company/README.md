# Пример: сеть кофеен

Компания, люди, суммы и поставщики вымышлены. Дата примера: 25 января 2027 года.

Начните с [целей](context/goals.md), затем откройте [бриф точки в Каспийске](projects/kaspiysk-opening/context/brief.md) и её [план](projects/kaspiysk-opening/context/exact-plan.md). В [личном брифе](context/me.md) видно, как общий проект распакован под одного менеджера.

```bash
python3 tools/harness.py map examples/coffee-company
```

```bash
python3 tools/harness.py check examples/coffee-company --today 2027-01-25
```

Проверка намеренно находит в примере просроченную задачу.
