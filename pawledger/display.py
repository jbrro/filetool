"""Human-readable views of the same results returned by --json."""

from .models import decimal


def _table(headers, rows):
    if not rows:
        print("No matching records.")
        return
    lines = [headers]
    for row in rows:
        lines.append([" ".join(str(value).split()) if value not in (None, "") else "-" for value in row])
    widths = [max(map(len, column)) for column in zip(*lines)]
    for line in lines:
        print("  ".join(value.ljust(width) for value, width in zip(line, widths)).rstrip())


def _age(pet):
    return f"{pet['age']}y" if pet["age"] is not None else "-"


def _list(pets):
    rows = []
    for pet in pets:
        dose, task, visit = pet["next_dose"], pet["next_task"], pet["next_visit"]
        timing = (dose["scheduled_time"] or f"#{dose['slot']}") if dose else ""
        rows.append([pet["name"], pet["species"], _age(pet), "archived" if pet["archived"] else "active",
                     f"{dose['date']} {timing} {dose['medication']}" if dose else "",
                     f"{task['due']} {task['name']}" if task else "", visit["date"] if visit else ""])
    _table(["PET", "SPECIES", "AGE", "STATUS", "NEXT DOSE", "NEXT TASK", "NEXT VISIT"], rows)


def _schedule(med):
    if med["interval"]:
        rule = f"every {med['interval']}d"
    elif med["day"]:
        rule = f"monthly day {med['day']}"
    else:
        rule = med["weekdays"] or med["schedule"]
    times = med["times"] or f"{med['slots']} slot(s)"
    return f"{rule} {times}"


def _meds(rows):
    _table(["PET", "MEDICATION", "DOSE", "SCHEDULE", "START", "END", "STATE", "SUPPLY", "REFILL AT", "NOTES"], [
        [row["pet"], row["name"], f"{row['dose']} {row['unit']}", _schedule(row), row["start"], row["end"],
         "disabled" if not row["enabled"] else "active" if row["active"] else "inactive",
         f"{row['supply']} ({row['supply_status']})" if row["supply"] is not None else "untracked",
         row["threshold"] if row["supply"] is not None else None, row["instructions"]] for row in rows
    ])


def _history(rows):
    _table(["DATE", "ID", "PET", "MED / TASK", "SLOT", "STATUS", "TIME", "WHO", "REASON / NOTE"], [
        [row["date"], row["id"], row["pet"], row.get("medication") or row.get("task"), row.get("slot"),
         row["status"] + (" (forced)" if row.get("forced") else ""), row.get("time"), row["who"],
         " ".join(filter(None, (row.get("reason"), row["note"])))] for row in rows
    ])


def _trend(trend):
    if not trend:
        print("No weight entries.")
        return
    print(f"Weight (kg): {trend['latest_kg']}  Min: {trend['min_kg']}  Max: {trend['max_kg']}")
    print(f"Change (kg): first {trend['change_kg']}  30d {trend['change_30d_kg']}  90d {trend['change_90d_kg']}")


def _show(result):
    pet = result["pet"]
    print(f"{pet['name']} ({'archived' if pet['archived'] else 'active'})  Age: {_age(pet)}")
    for key in ("species", "breed", "birthdate", "sex", "microchip", "vet", "phone", "allergies", "notes"):
        if pet[key]:
            print(f"{key.title()}: {pet[key]}")
    print("Medications:")
    _meds(result["medications"])
    print("Tasks:")
    _table(["TASK", "SCHEDULE", "LAST DONE", "DUE", "STATUS"], [
        [row["name"], row["weekdays"] or f"every {row['interval']}d", row["last_done"], row["due"],
         "OVERDUE" if row["overdue"] else "due today" if not row["days_left"] else "upcoming"]
        for row in result["tasks"]
    ])
    print("Recent doses:")
    _history(result["recent_doses"])
    print("Visits:")
    _table(["ID", "DATE", "TIME", "STATUS", "CLINIC", "REASON", "COST", "FOLLOW-UP", "NOTES"], [
        [row["id"], row["date"], row["time"], row["status"], row["clinic"], row["reason"],
         decimal(row["cost_cents"], 2), row["follow_up"], row["notes"]] for row in result["visits"]
    ])
    _trend(result["trend"])


def _agenda(result):
    print(f"Agenda {result['as_of']} through {result['through']}")
    rows = []
    for dose in result["doses"]:
        label = f"{dose['medication']} #{dose['slot']} ({dose['dose']} {dose['unit']})"
        details = " ".join(filter(None, (dose["status"], dose["who"], dose["time"], dose["reason"],
                                         dose["note"], dose["instructions"])))
        if dose["administrations"] > 1:
            details += f" WARNING: {dose['administrations']} administrations logged"
        rows.append([dose["date"], dose["scheduled_time"], dose["pet"], "dose", label, details])
    for task in result["tasks"]:
        days = task["days_left"]
        timing = f"OVERDUE {-days}d" if days < 0 else "due today" if not days else f"in {days}d"
        rows.append([task["due"], "", task["pet"], "task", task["name"], timing])
    for visit in result["visits"]:
        rows.append([visit["date"], visit["time"], visit["pet"], "visit", visit["reason"],
                     f"in {visit['days_left']}d {visit['clinic']}"])
    for visit in result["follow_ups"]:
        days = visit["days_left"]
        rows.append([visit["follow_up"], "", visit["pet"], "follow-up", visit["reason"],
                     f"OVERDUE {-days}d" if days < 0 else f"in {days}d"])
    rows.sort(key=lambda row: (row[0], row[1] or "24:00", row[2].casefold()))
    if rows or not result["refills"]:
        _table(["DATE", "TIME", "PET", "TYPE", "ITEM", "DETAILS"], rows)
    for med in result["refills"]:
        print(f"REFILL: {med['pet']} / {med['name']} - {med['supply']} {med['unit']} left ({med['supply_status']})")


def _adherence(result):
    print(f"Adherence {result['from']} through {result['to']}")
    rows = []
    for row in [*result["medications"], result["overall"]]:
        percent = row["on_time_pct"]
        rows.append([row.get("pet", "Overall"), row.get("medication"), row["scheduled"], row["given"], row["late"],
                     row["skipped"], row["missed"], row["pending"], f"{percent:g}%" if percent is not None else "-",
                     row["streak"]])
    _table(["PET", "MEDICATION", "SLOTS", "GIVEN", "LATE", "SKIPPED", "MISSED", "PENDING", "ON TIME", "STREAK"], rows)


def display(command, result):
    if "message" in result:
        print(result["message"])
        for warning in result.get("warnings", []):
            print(f"WARNING: {warning}")
    elif command == "list":
        _list(result["pets"])
    elif command == "show":
        _show(result)
    elif command == "weights":
        if result["weights"]:
            _table(["DATE", "KG", "NOTE"], [[row["date"], row["kg"], row["note"]] for row in result["weights"]])
        _trend(result["trend"])
    elif command == "meds":
        _meds(result["medications"])
    elif command == "agenda":
        _agenda(result)
    elif command == "adherence":
        _adherence(result)
    elif command == "history":
        _history(result["history"])
    elif command == "search":
        _table(["TYPE", "ID", "PET", "MATCHES"], [
            [row["type"], row["id"], row["pet"], "; ".join(f"{key}: {value}" for key, value in row["matches"].items())]
            for row in result["matches"]
        ])
    elif command == "stats":
        print(f"As of {result['as_of']}")
        print(f"Pets: {result['pets']}  Active meds: {result['active_meds']}  Low supply: {result['low_supply_meds']}")
        print(f"Doses this week: {result['doses_this_week']}  This month: {result['doses_this_month']}")
        print(f"Overdue tasks: {result['overdue_tasks']}  Upcoming visits: {result['upcoming_visits']}")
