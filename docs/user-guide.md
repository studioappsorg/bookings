# Bookings user guide

## Getting started

1. **Create your login.** The first visit asks for your name, business name, email, password and
   time zone. You're the owner.
2. **Your hours.** Which days, and from when to when. Breaks and split days come later.
3. **What people can book.** A name, a length, and how you'll meet.
4. **Share your link.** That's it: customers can book.

Then set up **Settings → Email** so customers get confirmations and reminders.

## Availability

- **Weekly hours.** Tick the days you work; add more than one period for breaks ("09:00–12:30" and
  "13:30–17:00"). *Copy to weekdays after* repeats a day's hours. Hours are in your own time zone
  (My account), and stay at the same clock time when daylight saving starts or ends.
- **More than one schedule.** "Summer hours", "Clinic days": add a schedule, then choose it on the
  booking types that should use it. One schedule is your default.
- **Dates with different hours.** A late start, a short day, or a day off. These replace your
  weekly hours for that date.
- **Time off.** Leave, public holidays and blocked time. Bookings already in that time stay; you're
  told about them so you can move them.
- **Most bookings in a day.** A limit across all your booking types.
- **Calendars that block times.** Connect your own calendar so customers can't book over other
  appointments. Only times are read, never what an event is.
  - *Google Calendar:* Settings → your calendar → *Secret address in iCal format*.
  - *Outlook.com / Microsoft 365:* Calendar settings → Shared calendars → *Publish a calendar*, ICS link.
  - *Apple iCloud, Fastmail, Nextcloud:* CalDAV, with an app-specific password.
  Calendars are read every ten minutes, or straight away with *Read now*.
- **See your bookings in your calendar.** Subscribe to your private feed address from Google,
  Outlook or Apple Calendar. Anyone with the address can see your bookings, so keep it to yourself;
  *Make a new address* turns the old one off.

## Booking types

Each booking type has its own link, `/book/<you>/<type>`, and is listed on your page `/book/<you>`
unless you choose *Only by its own link*.

| Setting | What it does |
|---|---|
| Length, and *customers may also choose* | 60 minutes, or a choice of 30/60/90 |
| How you'll meet | In person (address), phone (you call them, or they call you), Jitsi video (a private room per booking), your own meeting link, or the customer says |
| Least notice | Nothing can be booked sooner than this |
| Furthest ahead | How far ahead customers can book |
| Free time before / after | Kept clear around each booking |
| Start times every | 15, 30 or 60 minutes, or the length |
| Most a day | Of this booking type |
| Booking form | Extra questions: short or long answers, choices, tick boxes, phone, date, time. *Birth details* adds date, time and place of birth |
| I approve each booking first | Bookings wait for you; the customer is told when you approve or decline |
| Instructions | Shown after booking and in emails: parking, what to bring |
| Form to fill in beforehand | A FormStudio (or any) form link, in the confirmation |
| Reminders | Up to two reminder emails |
| Customers can cancel / reschedule online, up until | Their own changes, through the link in their emails |
| Offer the newsletter | An unticked "Send me the newsletter" box (Campaign) |

Changing a booking type doesn't change bookings already made.

## Bookings

The home screen shows the week (or a list). Times are in your time zone. Owners can show one
person or everyone. Requests waiting for approval are at the top.

Open a booking to see the customer's answers and their own time, add team notes, **Move** it
(owners can move it to someone else), **Cancel** it (with or without emailing them), or after the
time, mark that they **didn't come**.

**New booking** books for someone who rang or walked in. *Choose any time* books outside your
published hours; nothing can ever be booked on top of another booking.

## Groups

A booking type can be **a place in a group** instead of an appointment: a class, workshop or tour
that several people come to at once. Choose it at the top of a new booking type. A group has a
number of places in each session and, if you like, a waiting list (coming in a later release).

- **Sessions.** Each date and time a group runs is a session. Press **New session** on the home
  screen, pick the group, the day and time, who runs it, the room and the number of places.
  Sessions show in the week as one block with how many are booked (14/20).
- **Open a session** to see who's booked, **Add someone** who rang or walked in, cancel a place,
  or after it starts, mark who **didn't come**. When it's full, staff can still add someone
  *over the limit*, on purpose; customers never can.
- **Change** on a session changes that session only: its time, who runs it (cover), its room or
  its places. Everyone booked moves with it, and is emailed if the time changes.
- **Cancel session** cancels every place in it and emails everyone, with your reason.
- **The timetable** (Availability → Timetable) is the weekly pattern sessions are made from:
  "Vinyasa, Mondays 6:00 am, Alex, Main studio". **Add to the timetable** can put a class on
  several days at once, from a date and until one if you like. Sessions are made ahead, as far as
  the group can be booked, and keep their clock time across daylight saving. Times are in the
  business's time zone (Settings → Business).
- **Changing a timetable entry** asks what to do with sessions already made: change them too
  (any that people have booked, or that you changed by hand, stay as they are and are listed so
  you can check them), or leave them and change only new ones. **Stop or remove** ends it after a
  date, or takes it off altogether; booked sessions stay.
- **Cover.** If whoever runs a session is on leave or switched off, the session says **Needs
  cover**, in the week and on the home screen. Open it, choose someone else under **Change**, and
  everyone booked gets a *Change of teacher* email (you can untick it). If the timetable can't
  make a session because the person or room is already booked, it says so on the Timetable tab,
  with **Try again**.
- **Rooms** (Settings → Rooms) are optional: where groups meet and how many each holds. A room has
  one session at a time, and a session never has more places than its room holds.

**Customers book places themselves** on your class timetable, `/book/classes` (or one group's,
`/book/classes/<group>`), linked from your main booking page and from Settings → Booking page,
where there's also the code to show it on your website. They see each day's sessions in their own
time zone with places left, press **Book**, give their details and answers, and they're in. Their
confirmation link lets them cancel (until your cancel time); a place is never moved, so they
cancel and book another time instead. Sessions show only as far ahead as the group can be booked,
and close for booking at its least notice. Groups set to *only by its own link* stay off the page.

A session takes the time of whoever runs it, so nobody can book an appointment with them then.
Places in a session don't take anyone's time.

## Customers

Everyone who has booked, found by name, email or phone. Customers never need an account; they're
recognised by email address. Owners can **remove a customer's details** for a privacy request:
their bookings stay, without their name, email, phone or answers.

## Your staff (Instructors, Stylists, Team members…)

The owner chooses what the business calls its staff in **Settings → Business → What you call your
staff**: Team members (the default), Instructors, Teachers, Stylists, Practitioners, Therapists,
Coaches, Trainers, Consultants, Staff, or words of your own. The menu, this page, its buttons and
the customer email "Change of stylist" all use it. Messages can use it too, as `{staff}`.

The staff page shows what's on the timetable for each person each week, their hours, and anything
that needs cover. The owner and managers add and remove people here.

- **Add (instructor, stylist…):** their name and email. They can be put on the timetable straight away, and
  get their calendar link (one tap on their phone puts their classes in their calendar) and, if
  ticked, next week's classes by email each Sunday. They don't need to sign in. Behind StudioHub,
  tick **Can sign in to Bookings** and StudioHub emails them an invite; they'll open Bookings only.
- **Remove:** choose who takes their classes. Their timetable and every class to come move to that
  person, and people booked are told about the new teacher. Or choose nobody, and their classes show
  as needing cover. Their past classes keep their name. Behind StudioHub they can no longer open
  Bookings; anything else they use stays as it is.

## Settings

- **Organisation:** name, website, logo, booking page colour, default time zone, week start, 12 or 24-hour times.
- **Team:** everyone who signs in, and their roles. Staff are added on the staff page (Instructors, Stylists… as you call them). Someone leaving? *Switch off* keeps their bookings.
- **Booking page:** your links, and the code to show the booking page in your website.
- **Email:** your SMTP service (Postmark, SMTP2GO, Mailgun, AuthSMTP or any SMTP server). *Not sent yet* lists anything still being retried.
- **Messages:** reword any email, or switch it off. `{placeholders}` fill in the booking's details.
- **Integrations:** Campaign, your own Jitsi server, API keys and webhooks. (Behind StudioHub, people sign in there.)
- **Security:** require two-factor login for everyone.
- **Backup:** download everything, or bookings and customers as CSV.
- **Audit log:** who changed what, kept for a year.

## Showing the booking page on your website

```html
<div data-bookings="https://book.example.com/book/jane"></div>
<script src="https://book.example.com/embed.js" async></script>
```

In WordPress, use a *Custom HTML* block. The frame grows to fit the page. Use `/book/` for
everyone, `/book/jane` for one person, or `/book/jane/consultation` for one booking type.
