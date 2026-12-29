# Schedules (4D) and costs (5D)

Part of the `ifc` skill. Read this for tasks, construction schedules, bills of
quantities and cost estimates stored in the model.

Import `ifcopenshell.api.sequence` with stdout redirected: without the `networkx`
package it prints a note there, which breaks scripts that print JSON.

## Reading a schedule

`ifcopenshell.util.sequence`: `get_root_tasks(schedule)`, `get_nested_tasks(task)`,
`get_task_outputs(task)` for the elements a task builds, `get_tasks_for_product(el)`.
Dates are ISO text; `ifcopenshell.util.date.ifc2datetime` converts dates and
durations.

- **IFC4 and later:** `task.TaskTime` has `ScheduleStart`, `ScheduleFinish`,
  `ScheduleDuration` and the actual values.
- **IFC2X3:** `IfcTask` has no `TaskTime`. The dates hang on
  `IfcRelAssignsTasks.TimeForTask`, an `IfcScheduleTimeControl` with
  `IfcDateAndTime` objects, and durations are plain numbers in the project's time
  unit, usually seconds.

Report tasks without dates, tasks without elements and elements without a task:
"built in week 26" is only as good as that coverage.

## Writing a schedule (IFC4 and later)

`ifcopenshell.api.sequence`: `add_work_schedule`, `add_task`, `add_task_time`,
`edit_task_time`, `assign_product(relating_product=el, related_object=task)`,
`assign_sequence(relating_process=a, related_process=b)`.

- **Linking two tasks moves the second one.** Its start becomes the first free
  moment after the first task, whatever date you had set.
- **Without a calendar, Saturday and Sunday are working days.** A task planned for
  Monday then starts on Saturday. For a five-day week: `add_work_calendar`;
  `add_work_time(work_calendar=, time_type="WorkingTimes")`;
  `assign_recurrence_pattern(parent=, recurrence_type="WEEKLY")`;
  `edit_recurrence_pattern` with `{"WeekdayComponent": [1, 2, 3, 4, 5]}`; then
  `ifcopenshell.api.control.assign_control` for each task and
  `{"DurationType": "WORKTIME"}` on its task time. Then set the dates of every task
  without a predecessor again and call `cascade_schedule` for each.
- Times of day are normalised to 09:00 and 17:00.
- Set everything first, then read all dates back and show them to the user as a
  table. Do not report the dates you put in.

## Costs

`ifcopenshell.util.cost`: `get_root_cost_items(schedule)`,
`get_nested_cost_items(item)`, `get_total_quantity(item)`,
`calculate_applied_value(item, value)`.

- `calculate_applied_value` is the rate per unit. The total is rate times
  `get_total_quantity(item)`; if that is `None`, the value is already the total.
- It ignores the `UnitBasis` of a cost value: with a price per 100 m², divide by 100.
- The currency is an `IfcMonetaryUnit` of the project. If there is none, say so;
  never assume euros.
- Prices come from the user. Never fill in typical ones.

Writing (IFC4 and later), with `ifcopenshell.api.cost`: `add_cost_schedule`, `add_cost_item`,
`add_cost_value`, `edit_cost_value(attributes={"AppliedValue": 100.0})`,
`assign_cost_item_quantity(cost_item=, products=, prop_name="NetSideArea")`.

**`assign_cost_item_quantity` takes the quantity stored on each element and skips
elements that have none, without a word.** Nine walls of which five carry
`NetSideArea` are priced as five. Compare the number of `CostQuantities` with the
number of elements, and run `takeoff.py` first: a wrong stored quantity becomes a
wrong price.
