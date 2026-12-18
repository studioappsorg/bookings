# Changelog

## 0.32.0

- **Inbox's calendars** (behind StudioHub, with Inbox 0.11): each appointment someone takes and
  each class they teach goes on their Inbox calendar, in one called *From Bookings*, and changes or
  comes off as it's moved, reassigned or cancelled. Things that have simply passed stay there.
- **Busy in Inbox, busy here**: the times someone is busy in their own Inbox calendar (a dentist's
  appointment, a meeting) count like a connected calendar, so customers can't book over them.
  Read every ten minutes; only the times, never what or where.
- Without Inbox, nothing changes. If Inbox doesn't answer, Bookings waits ten minutes and tries
  again, losing nothing.

## 0.31.0

- **Fits the screen it's on**, as AstrologyStudio does: Bookings scales itself to the window, a
  little smaller on a small laptop (down to 80%) and larger on a big screen (up to 140%), so a
  screen shows in full with nothing cut off and no empty space around it. It follows the window as
  you resize it. Phones keep their own size, and printing is always at 100%.
- **Text size**, in StudioHub's Appearance: Fit to screen (the standard), or a set 90%, 100%, 115%
  or 130%, for that device. Bookings follows it.
- Uses @studioapps/ui 0.7.0.
- Booking pages (the ones websites show) stay at their own size.

## 0.30.0

- **A group's classes, for Groups.** Groups may read the timetable through StudioHub to show a
  group's classes in its Events tab: a new answer, `classes.types` (the kinds of class), and
  `classes.upcoming` now says each class's `type_id`. Groups can't book, cancel or see who's
  booked: those stay Members' alone.

## 0.28.0

- **Call your staff what you call them.** Settings › Business › *What you call your staff*: Team
  members (the default), Instructors, Teachers, Stylists, Practitioners, Therapists, Coaches,
  Trainers, Consultants, Staff, or your own words. The menu, the staff page, its buttons and the
  customer email "Change of stylist" use it; messages can use it as `{staff}`.
- The staff page and its emails no longer assume classes are taught: "You're taking Vinyasa",
  "Here's what you're taking next week".

## 0.27.0

- **Add and remove instructors on the Instructors page,** in one step each, for the owner and
  managers. Adding takes a name and an email: they can teach straight away, get their calendar
  link and, if ticked, the Sunday email, and needn't sign in. Behind StudioHub (0.14.0 or later),
  **Can sign in to Bookings** has the hub email them an invite, for Bookings only. Removing asks
  who takes their classes: their timetable and classes to come move to that person (people booked
  are told), or are left needing cover. Their history stays, and behind StudioHub, Bookings is
  taken away from them and nothing else.
- Every instructor now has a card on the Instructors page, with whether they sign in, their
  calendar link and the Sunday email, even in a week with no classes.

## 0.26.0

- **The demo loads classes that need packs.** Demo's class types can say `needs_credit`, and each
  place what happened to its class (`credit`: held, used, returned or waived) with the same name
  Members uses for it, so the roster and Members agree.
- **And waiting lists**: people waiting for a full class, and a place offered to the first in line.
- **And instructors' calendars**: every team member gets a calendar link, and those Demo picks get
  the weekly email of next week's classes.

## 0.25.0

- **Calendar links for instructors who never sign in.** In Settings > Team, the owner or a manager
  presses **Send calendar link** beside someone: they get an email to open on their phone, tap
  Add to calendar, and their classes and bookings appear in Apple, Google or Outlook Calendar and
  keep themselves up to date (cover, new times, cancellations). `GET /users/{id}/calendar-link`,
  `POST /users/{id}/calendar-link/send`.
- **Emails when a class changes:** the instructor covering a class ("You're teaching Yin…,
  covering for Mei"), the one handing it over, and the instructor of a class that moves or is
  cancelled. Not for changes they made themselves. On by default; each person can turn them off
  in My account, and the owner in Settings > Team.
- **A weekly email** of next week's classes with how many are booked, sent on Sunday afternoon
  (organisation time) to anyone who turns it on.
- **Instructors** (for the owner, managers, and the team when they can see each other's
  calendars): who's teaching what each week, hours this week and this month, and the classes
  that need cover, each with a link to choose who covers. A schedule, not pay.

## 0.24.0

- **Waiting lists.** A full class whose type has "A waiting list when it's full" ticked lets
  people join its list: on the public timetable, in the member area (for classes that need a
  pack), or staff add them ("Put them on the waiting list instead").
- **A place that comes free goes to the first in line.** A cancel, more places, or someone
  further up letting it go: the next person is emailed "A place is free" and has until a deadline
  to take it. The place is kept for them meanwhile, so nobody else can book it. Taking it books
  it (with a class from their pack, in the member area, for a class that needs one); No thanks,
  or the deadline passing, offers it to the next.
- **The deadline** is in Settings > Organisation (2 hours unless changed), but never more than
  half the time left before the class. Nothing is offered in the last 15 minutes.
- **Staff** see the waiting list under the people in a session, with who's been offered a place
  and until when, and can take people off it. "Places left" counts places kept for the list.
- A cancelled session closes its list. `POST /public/sessions/{id}/wait`,
  `/public/offers/{token}` (accept, decline, leave), `POST`/`DELETE /sessions/{id}/waitlist`;
  for Members, `classes.wait`, `classes.leave`, `classes.accept`, `classes.decline`.

## 0.23.0

- **Classes that need a pack or membership** (behind StudioHub 0.12.0, with Members 0.8.0): tick
  it on a group type, under "Places in each session", and say how many classes a place uses
  (usually 1).
  - **Members book them in the member area**, signed in there, with a class from their pack.
    Bookings' public timetable sends people there to book them.
  - **Staff adding someone** hold a class from their pack. With none left, Bookings says so and
    names the packs that would do; tick "Give them the place without using a class" to add them
    anyway.
  - **Cancelling** before the cut-off gives the class back; later, or not coming, uses it; a class
    that ends uses everyone's who came. Staff cancel with the class given back, or choose
    "Cancel, class used". A cancelled session gives everyone's back. The roster shows each place's
    class ("Using a class", "Class used", "Class given back", "No class used").
  - **The cut-off** is in Settings > Organisation: 2 hours before the class unless changed.
  - Members is told straight away, and again by the background worker if it couldn't be reached.
- **Members asks Bookings** through the hub (`answers`): `classes.upcoming`, `classes.session`,
  `classes.book`, `classes.cancel`, `classes.mine`.

## 0.22.0

- **Who's free**, a new page for whoever takes the call: pick a day and see everyone who can be
  booked, with each person's free times for each thing they offer. The owner and managers press a
  time to book it for the customer, straight to their name and email.
- **The team calendar.** Team members now see everyone's bookings, classes, customers and free
  times, so they can answer "is Mei free on Tuesday?", but change only their own. The owner can
  turn this off (Settings > Organisation > Team calendar), and then each team member sees only
  their own, as before.
- **A Manager role**, between Owner and Team member: sees and runs everyone's bookings, classes,
  customers and availability (booking for anyone, moving, cancelling, approving, marking
  no-shows, the whole team's calendar feed), but doesn't change the settings or the team. Set it
  in Settings > Team, or in StudioHub's People (Bookings: Manager).
- A booking or class you can see but not change says whose it is, and shows no buttons to change
  it.

## 0.21.0

- **The Demo module's sample business** (StudioHub 0.10.1 and the Demo module): Bookings loads
  Swan River Yoga's team, rooms, classes and weekly timetable, the last 12 weeks of classes with
  who came, the next 4 weeks as booked so far, and some one-to-one bookings, when StudioHub asks
  (`GET` and `POST /_studio/accounts/{account}/demo[/load]`, format 1 from studioappsorg/demo
  `docs/formats/bookings.md`). Loaded sessions are tied to their timetable dates, so the timetable
  carries on from them without making any twice. Instructors who don't sign in to StudioHub are
  team members who can be booked. Only into an empty account, or in place of the sample data on a
  reset. Nobody is emailed about what's loaded.

## 0.20.1

- **Fixed: Bookings wouldn't start behind StudioHub** where Timekeeper had been installed. On
  start it tried to move Timekeeper's old folder to its new name, but behind the hub that folder
  belongs to Timekeeper's own server user, so it stopped with "permission denied" and the hub
  removed it as unhealthy. Behind StudioHub it now leaves Timekeeper's folders alone (Bookings
  starts with its own, empty data), and running on its own a folder it can't move is logged and
  left where it is, never stopping the app.

## 0.20.0

**Groups (G3): customers book places themselves.**

- **The class timetable** at `/book/classes`: each day's sessions in the customer's own time zone,
  with who runs it, the room, the length and places left; filter by group, a week at a time.
  One group's at `/book/classes/<group>`. Works on a phone.
- **Book a place:** name, email, phone (optional) and the group's questions, and they're in, with
  the same confirmation email, calendar file and private link as an appointment. Places are counted
  again on booking: a full session says so, and the last place can only go once.
- **Booking opens and closes** with the group's settings: sessions further ahead than it can be
  booked aren't shown, and ones within its least notice show as closed.
- **The private link** cancels a place (until the group's cancel time) and links to other times;
  it never moves it.
- **Links and embeds:** the main booking page lists classes; Settings → Booking page has the class
  timetable's links and the code to show it, or one group's, on a website; Booking types copies a
  group's class link.

## 0.19.0

**Groups (G2): the timetable, and cover.**

- **Availability → Timetable:** the weekly pattern group sessions are made from, a column per
  day. **Add to the timetable** puts a class on one or several days, with who runs it, its room
  and places, from a date and optionally until one. Times are in the business's time zone and
  stay the same clock time across daylight saving.
- **Sessions are made ahead**, as far as each group can be booked, by the worker (and straight
  away when the timetable changes). Each is a real session: changing one week changes that week
  only.
- **Changing an entry** asks about sessions already made: *change them too* (booked ones, and
  ones changed by hand, stay as they are and are listed to check) or *only new ones*. **Stop or
  remove** ends it after a date or removes it; booked sessions stay.
- **A date it can't make** (the person or room already booked) is shown once on the Timetable
  tab with **Try again**, and on StudioHub's home.
- **Cover:** a session whose teacher is on leave or switched off says **Needs cover** (in the
  week, the session and StudioHub's home). Choosing someone else under Change sends everyone
  booked a new *Change of teacher* email, which can be reworded in Settings → Messages.
- **Coming up** on the left shows a session once, with how many are coming.

## 0.18.0

**Groups (G1):** classes, workshops and tours, where several people book the same session.

- **A booking type can be a place in a group.** Choose it at the top of a new booking type. A
  group has a number of places in each session and a waiting list switch (the waiting list itself
  comes in 0.21.0). Groups have one length, need no approval and can't be rescheduled: a place
  moves only with its session.
- **Sessions:** **New session** on the home screen adds one, with who runs it, its room and its
  places. The week and the list show each session once, with how many are booked (14/20).
- **A session, in a box over the week:** who's booked, **Add someone**, cancel a place, mark who
  didn't come, and **Change** (this session only: time, who runs it, room, places, a team note).
  Everyone booked moves with it and is emailed about a new time. **Cancel session** cancels every
  place and emails everyone.
- **Never over the limit by accident.** Places are counted inside one write transaction, and a
  trigger refuses one more than the session has. Staff can add someone *over the limit* on
  purpose. Twenty people pressing Book on the last place get one place between them (tested).
- **Rooms** (Settings → Rooms): where groups meet and how many each holds. One session in a room
  at a time; never more places than the room holds.
- **Time:** a session takes its team member's time, so no appointment can go on top of it, and
  calendar feeds show it once with its count. Places take nobody's time.
- **When someone leaves**, Move → With moves their sessions too.
- `GET /bookings` leaves places out unless `places=true` (or a customer's bookings are asked for).
  New: `/sessions`, `/sessions/{id}/places`, `/rooms`.
- **Fixed:** the top bar still said Timekeeper.

## 0.17.0

**Timekeeper is now called Bookings.** Every Studio app is named for what it does, and
"Timekeeper" sounded like tracking hours. Nothing else changes; group bookings come next.

- The app, its emails and its help say **Bookings**. The command is `bookings`, the package
  `studioapps.bookings`, the image `ghcr.io/studioappsorg/bookings`, and behind StudioHub or on
  hosted it lives at `/bookings`.
- **Your data moves by itself.** On start, `<data>/<account>/timekeeper/timekeeper.db` becomes
  `<data>/<account>/bookings/bookings.db` (with its backups), and behind StudioHub the install's
  secret key moves from `_apps/timekeeper` to `_apps/bookings`. A folder that's already there is
  never overwritten.
- **Installed with the installer?** Run the new one (`getstudioapps.com/bookings`). It stops
  Timekeeper, moves `/opt/studioapps/timekeeper` to `/opt/studioapps/bookings`, swaps the
  `timekeeper` command, daily backup and Caddy site for Bookings' ones, and keeps your domain.
- **For one more release:** `TIMEKEEPER_*` variables are still read when the `BOOKINGS_*` one
  isn't set (with a warning), webhooks carry `X-Timekeeper-Signature` as well as
  `X-Bookings-Signature`, and embed snippets with `data-timekeeper` still work.
- **Fixed for the new name:** behind StudioHub the app is at `/bookings` and its week view is
  `/bookings` too, so `/bookings/bookings` bounced back to the start. Paths are now taken off the
  front once only. The API docs (`/api/docs`) still find their file under the app's path.

## 0.16.3

- **More answers** closes the How to panel on the way to Help.

## 0.16.2

- **Lists in popups fill the popup** instead of showing three rows, and nothing in a popup scrolls:
  more rows are on the next page. (studioapps-common 0.4.1)

## 0.16.1

- **Records open in a popup over their list**, so closing one leaves you where you were. Their
  addresses still work.

## 0.16.0 (2026-12-09)

- **Shared code:** StudioHub's checks, the database, ids and errors come from studioapps-common.
  Nothing looks or works differently.

## 0.15.0 (2026-12-08)

An app, not a web site: on a computer the window doesn't scroll.

- **Side panels on every screen:** what to do next and who's coming up on the left, How to on the
  right. Help moves there from the menu.
- **The week fits the window**, and bookings at the same time sit side by side.
- **Boxes, a step at a time,** for a new booking and a booking type; boxes for moving, cancelling,
  approving, time off, days with different hours, calendars, people, keys and webhooks.
- **Choosing a time** shows a week's days, then the free times on one of them.
- **Tabs** for Availability, Settings, a booking and a customer. Old addresses still work.
- **Add a break** splits the day's hours, in place of adding time after them.
- **Pages:** bookings, customers and history show a page at a time. `GET /customers` gives a
  `total`; `GET /audit` takes an `offset` and then gives one too.
- Behind StudioHub, Timekeeper no longer shows its own team, email, security and account set-up.
- **Fixed:** forgetting to choose a time, or putting in hours that don't make sense, said only
  "Something went wrong".

## 0.14.1 (2026-12-06)

- **Behind StudioHub, every email goes through the hub** (StudioHub design §5.3): booking
  confirmations, changes, reminders (with their calendar file) and test messages are handed to
  StudioHub, which sends them with the account's sending setup, through Campaign's Notifications
  when Campaign is there. Timekeeper's own SMTP settings aren't used, and Settings → Email says so.
  If the hub can't be reached, the email is retried later; it's never sent another way.
- **Fixed:** behind the hub without Timekeeper's own SMTP set up, booking emails were quietly
  dropped. They now go through the hub.

## 0.14.0 (2026-12-06)

StudioHub automations (F6, contract 2):

- **Actions `booking.create` and `booking.cancel`** for the hub's automations, at
  `POST /_studio/accounts/{a}/actions/{action}`, signed, through the same code as the team's own
  booking and cancelling. Each is done once per `Idempotency-Key`, kept with the booking for 7
  days. For owners' automations only. The history names the automation.
- **Events carry `caused_by`** when an automation's step made the change, so the hub can stop
  loops. `booking.created` and `booking.cancelled` have examples in the manifest.
- **Webhooks send the contract 2 body** (`id`, `type`, `account`, `occurred_at`, `actor`, `data`,
  `link`), the same event the hub gets. `event`, `sent_at` and `booking` stay until 0.16.

## 0.11.1 (2026-12-05)

- **No stray scrollbar behind StudioHub.** Screens that fill the window take the StudioHub
  bar's height off, using the `--studiohub-bar` variable the bar sets (StudioHub 0.1.3 and later).
  On its own, the app fills the window as before.

## 0.11.0 (2026-12-04)

BookingStudio is now **Timekeeper**, and joins the other Studio apps' layout. Nothing was ever
released under the old name, so there's nothing to migrate.

- Repository `studioappsorg/timekeeper`, image `ghcr.io/studioappsorg/timekeeper`, install address
  `https://getstudioapps.com/timekeeper`, command `timekeeper`.
- Code in the shared `studioapps` namespace: `studioapps.timekeeper`.
- Settings are `TIMEKEEPER_*`; each account's data is `<data>/<account>/timekeeper/timekeeper.db`;
  hosted installs live at `/timekeeper`.
- MailStudio is now Campaign, in the app and its API (`/api/v1/integrations/campaign`).
- Releases can be started from GitHub (Actions → Release → Run workflow), as for Ledger.
- **Behind StudioHub** (`STUDIO_HUB=on`): sign-in, the account and roles come from the hub's
  gateway; the hub's `/_studio/` calls (manifest, provisioning, people, sync, stats, moving logins
  over); customers' pages listed as public paths; StudioHub's bar on the team's pages.
- The earlier "Sign in with Studio" (OpenID Connect to Pocket ID, roles from groups) is gone:
  StudioHub's gateway replaced that design.
- Cookies are `tk_…` and API keys `tkk_…`.
- The installer runs Timekeeper behind the server's shared Caddy (studio-edge 0.1.0, pinned by
  SHA-256), in `/opt/studioapps/timekeeper`, so other Studio apps can share the server. The
  `timekeeper` command gains `logs access`, `two-factor-off` and `uninstall`.
  `install/server-test.sh` runs the real installer on a throwaway VM.
- Tested behind a real StudioHub and Caddy (`tests/live`, also in CI).
- Fixed: the team's pages (`/bookings`) could be shown in another website's frame, because the
  booking pages' rule matched them too. The organisation's booking page link is now `/book/`.
- Behind StudioHub, webhooks, calendars and Campaign can't be pointed at the Studio apps' own
  network; on a hosted hub, at no private address.
- Version numbers restart at 0.11.0, like the other apps before their 1.0; the BookingStudio 0.2–1.0 commits are kept.

## 1.0.0 (2026-11-25)

- Hardening: daylight-saving and time-zone tests through the booking page, hosted-mode tests,
  private addresses refused on hosted installs, browser smoke test, documentation.
- Hosted mode: one install serving many accounts at `<account>.getstudioapps.com/booking`,
  each in its own folder; `bookingstudio account create | list | delete`.

## 0.10.0

- One-line installer (Docker, Caddy, daily backups), backup and CSV export, first-run welcome
  steps, help, phone layout.

## 0.9.0

- API keys, signed webhooks, MailStudio newsletter sign-ups, own Jitsi server, Sign in with Studio.

## 0.8.0

- Connected calendars (iCal address or CalDAV), private calendar feeds, Jitsi rooms, embed script.

## 0.7.0

- Customer manage links (move, cancel, add to calendar), approvals, week and list views, booking
  detail, booking for customers, customers with notes and removal of personal details.

## 0.6.0

- Outbox and background worker; confirmation, reminder and team emails with calendar files;
  rewordable messages; retries.

## 0.3.0 – 0.5.0

- Scheduling engine ported from Cal.diy with its tests; schedules, overrides and time off; booking
  types; public booking pages; atomic booking with an overlap trigger.

## 0.1.0 – 0.2.0

- Foundation on the Studio Apps stack; owner setup, login with emailed two-factor codes, password
  resets, team and roles, organisation and email settings, audit log.
