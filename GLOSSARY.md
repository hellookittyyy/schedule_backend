# Schedule

A university timetable: what each group studies in a semester, and when, where and with whom each class takes place.

## Planning

**Semester**:
A dated term with its own daily period timetable and weekends, inside which all its time slots, study plans and lessons live.

**Time slot**:
One numbered period on one date of a semester.
_Avoid_: pair (as a slot), period (alone)

**Holiday**:
A date of the semester with no time slots.

**Extra working day**:
A weekend date that gets time slots and keeps its real weekday.

**Blocked period**:
A time slot kept but unavailable for planning, either weekly or on one date.

**Study plan**:
The requirement that one group or one stream has a given number of classes of one subject and class type with one teacher in a semester.
_Avoid_: plan item, course load

**Stream**:
A set of groups that attend the same classes together; a study plan targets either one group or one stream, never both.

**Constraint**:
A semester rule limiting when or how much one teacher, group, stream or room may be used (day off, time block, daily maximum), or linking two study plans in a chain.
_Avoid_: restriction, rule (alone)

**Chain**:
A constraint that a follower study plan's lessons come after its leader study plan's lessons, separated by a gap measured in periods.
On a manual move only the follower is checked, and any placed leader lesson that fits the gap satisfies it.
_Avoid_: sequence, dependency

## Timetable

**Lesson**:
One class of a study plan; it is placed when it has a time slot and a room, and unplaced otherwise.
_Avoid_: pair, class (as a record)

**Placement**:
The time slot and room given to a lesson.
_Avoid_: assignment, allocation

**Unplaced lesson**:
A lesson without a placement, waiting to be placed by hand or by the next generation.
_Avoid_: unassigned lesson, orphan

**Locked lesson**:
A lesson the user has fixed; generation never moves, deletes or re-creates it, whether it is placed or unplaced.
_Avoid_: pinned, frozen

**Occupancy**:
Which teachers, groups and rooms are already taken in each time slot and how many lessons each has per day; a group is also occupied by its streams' lessons.
_Avoid_: busy-ness, load (for a single slot)

**Generation**:
Replacing all unlocked lessons of a semester with new placements computed from its study plans, constraints and locked lessons.
_Avoid_: auto-schedule, rebuild

## Checks

**Staff user**:
A user with `is_staff`: the only one who may change data through the API, while everyone may read.
_Avoid_: admin (alone), editor

**Conflict**:
A violation that makes a placement impossible (teacher, group, stream or room already busy; wrong room type or too small; slot unavailable or in another semester; no free room; locked lesson) and is always refused.
_Avoid_: clash, collision

**Constraint violation**:
A placement that breaks a semester constraint (day off, time block, daily maximum, chain order, one exam per day) and is refused unless the staff user confirms it.
_Avoid_: soft conflict, warning

**Override**:
Confirming a constraint violation on a manual move with `confirm_constraints`; it never applies to conflicts.

**Slot report**:
For one lesson, every available slot of its semester marked free, constraint or conflict, with the reasons and a count per reason, explaining why the lesson is unplaced.

**Feasibility issue**:
A reason found before generation why the semester's data cannot be placed in full (a teacher or group with more lessons than usable slots, a study plan no room can hold) or may be hard to place (a room type with fewer room-slots than lessons).
_Avoid_: error, validation error
