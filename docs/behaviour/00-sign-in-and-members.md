# Chapter 0: sign-in and members

Part of the behaviour catalogue (owner, 2026-11-27): every page and action of the chapter, its rules and numbers, who
may do it, what it logs, both looks and three languages, and the gaps. Read from the code at `main` a63f0574
(2026-12-03); every claim cites the file and line it was read from, as the lines stand at `main` f3794bf8
(2026-12-04: the citations moved with newlook-dialogs-4 and newlook-reads-admin). The end-to-end walk of this chapter is
`core/tests_e2e_story.py` (`Story.chapter_00`), run by `core/tests_e2e_ch00_01.py`.

## 0.1 Who is who

| Kind of person | How it is made | What it may do |
|---|---|---|
| Platform admin | a Django superuser, made on the server with `manage.py createsuperuser` (docs/ops/first-admin.md:5-12); no page makes one, and the Users form never sets the flag (core/forms.py:80-83) | everything (Django's superuser passes every `has_perm`), and the only one who manages roles and users: their permissions (`auth.*_group`, `auth.*_user`) are in no access area, so no role can grant them (core/resources.py:1-2, core/access.py:7-9, config/navigation.py:58-59) |
| Member | an account the platform admin creates on Company > Administration > Users (core/resources.py:79-88) | exactly what the roles ticked on the account allow (core/forms.py:102: "Without a role they see only the overview") |
| Person without an account | an HR employee row with no account (chapter 1, hr/models/employee.py:24-26) | nothing: never signs in |

## 0.2 Pages and actions

| Page (address) | Action | Who | Code |
|---|---|---|---|
| Sign in (`/accounts/login/`) | GET the form; POST username + password; a `next` field keeps where the person was going | everyone (signed out) | Django's `LoginView` via config/urls.py:34; template templates/registration/login.html:1-16 |
| Sign out | POST only (the menu's form) | signed in | templates/app_base.html:114-116; `LOGOUT_REDIRECT_URL = 'login'` config/settings.py:407 |
| Change password (`/accounts/password_change/`) | old password + new twice; stays signed in | every signed-in person, no right needed (the routes sweep's named exception, README "Every page asks for a right") | Django's `PasswordChangeView` via config/urls.py:34; templates/registration/password_change_form.html; menu link templates/app_base.html:113 |
| Forgot your password? (`/accounts/password_reset/`) | an address; the same answer for every address | everyone | config/urls.py:30-31, core/forms.py:137-148, core/accountmail.py:518-533 |
| Set password (`/accounts/reset/<uid>/<token>/`) | the link of an invitation or a reset mail; new password twice | the holder of the link | core/views.py:19-45 (`SetPasswordView`), config/urls.py:33 |
| Roles (`/roles/`) | list (each role's number of users and its rights), create (also from a ready role, `/roles/ready/`), edit, delete | platform admin | core/resources.py:19-55, core/urls.py:17, templates/core/role_list.html:15, templates/core/role_list.html |
| Users (`/users/`) | list (username, name, address, roles, active, invitation, last sign-in, platform-admin badge), create, edit; no delete | platform admin | core/resources.py:79-217 (`actions = ('add', 'change')` line 69), templates/core/user_list.html |
| Send invitation (again) (`/users/<id>/invite/`) | POST only; the person's row is locked while it is written | platform admin (`change`) | core/resources.py:58-76, 160-162 |
| Language switch (`/language/`) | POST a language; saved on the account when signed in | everyone | core/views.py:48-56 |
| Django admin (`/admin/`) | read-only lists of the audited records, a Restore action (chapter 1) | staff (the platform admin) | core/admin.py:12-55; users and roles are taken out of it so nothing changes them without a trace (core/admin.py:75-77) |

No page registers a new account, and no page deletes one (people are deactivated: core/resources.py:85).

## 0.3 Rules

### Signing in
- Every page needs a signed-in person unless its view is marked `@login_not_required`: Django's
  `LoginRequiredMiddleware`, as `core.middleware.SignInRequiredMiddleware` (config/settings.py `MIDDLEWARE`). A
  signed-out request is sent to `/accounts/login/?next=<path>` (`LOGIN_URL`). Held for every route by
  core/tests_routes.py:113. A form sent by someone no longer signed in (the session ended with it open) is not saved,
  and the sign-in page and the page it leads back to say "What you entered was NOT saved — enter it again." (since
  core-fixes-4 REVIEW-1 M6). Said once (REVIEW-2 L2): a mark in the session, never in an address, taken by the first
  page after the sign-in that says it, so Back or a reload after the entry was made again says nothing; a mark older
  than 30 minutes is dropped, and it is said only to the person whose form it was (the one last signed in on that
  browser, cookie `signed_in_as`): another person signing in there is never told (farm/tests/test_unsaved_after_sign_out.py).
- A signed-in person with no role is refused (403) everywhere but a short named list (core/tests_routes.py:123).
- The sign-in form asks for a username and a password only: **no second factor** (docs/ops/first-admin.md:14-18). After
  five wrong passwords the next try waits, 30 seconds growing to 15 minutes, never a lock; a browser the person has signed
  in on has its own count (core/signin.py, 0-G2). In front of it a guesser is slowed by the proxy (`PROXY_SIGNIN_PER_MINUTE`, 10 submitted forms a minute per client address:
  deploy/compose.yml:286, deploy/proxy/templates/farm.conf.template:9) and the network in front of it.
- An inactive account cannot sign in, and its open session ends at its next page (Django's `ModelBackend` refuses an
  inactive user both at sign-in and when the session's user is read). Walked in `Story.chapter_00` step 0.9.
- An account created on the Users page has no usable password (core/forms.py:115-117), so it cannot sign in until
  the person sets one through a link (core/tests_account_mail.py:108).
- Sessions (since core-fixes-4, 7-G9 and 0-G8, REVIEW-06-08 M4): a session ends 8 hours after its last use and in any
  case 14 days after its sign-in (`SESSION_IDLE_MINUTES`, `SESSION_MAX_DAYS`, from the environment; config/settings.py),
  renewed by use at most every 5 minutes; a timed poll is no use (X-Poll), a monitoring wall's polls are, for the wall
  only: any other page counts the 8 hours from the last use that was not the wall's, so leaving a wall nobody used for 8
  hours asks for the sign-in (REVIEW-1 M2); a session from before these rules (no sign-in time) is ended, and the server
  does not start on an idle time under 5 minutes or past the maximum, or a maximum past 90 days (`core.E010`, REVIEW-1
  L7) (core/middleware.py `SessionTimeMiddleware`; core/tests_session_time.py, monitoring/tests/test_pages.py
  `WallTests`).
  Secure cookies in production (config/settings.py, `SESSION_COOKIE_SECURE`). The story signs its people in again after
  every night (`Story.signs_in_again`).
- A page whose menu line is hidden for the person is refused at its address too (core/middleware.py:237-251).

### Passwords
- Django's four validators: similarity to the account, minimum length (8), common passwords, all digits
  (config/settings.py:208-221). They run on the change page and the set-password page; no page sets another person's
  password. **`manage.py createsuperuser` may skip them**: asked interactively it offers "Bypass password validation?",
  and run without questions (`--noinput` with `DJANGO_SUPERUSER_PASSWORD`, as the story does) it does not run them at
  all, so the strongest account is the one whose password may be weakest (GAPS 0-G7).
- A link (invitation or reset) works once, until the password is set, the address changes, the account is deactivated,
  the account signs in (Django's token holds `last_login`, core/accountmail.py:362-364) or `ACCOUNT_LINK_HOURS` (24 h)
  pass, whichever comes first. Several invitations sent within the 24 hours are each valid until one is used (core/accountmail.py:1-6, 361-373; config/settings.py:336-340).
  Setting a password through any link kills every other link of the account (the token holds the password hash).
- The link starts with `PUBLIC_BASE_URL`, never with the request's Host header (core/accountmail.py:5-6;
  core/tests_account_mail.py:97).
- "Forgot your password?" answers every address the same way and does no work for it in the request
  (core/forms.py:142-148, core/accountmail.py:518-523); the worker sends one reset mail to each active account with that
  address, case-insensitively (core/accountmail.py:535-540), at most `PASSWORD_RESET_MAILS_PER_HOUR` (3) an hour to one
  account, a failed one counting for five minutes (core/accountmail.py:543-569; config/settings.py:342-344). Worked
  number: four requests in an hour send three mails (`Story.chapter_00` step 0.7).
- A mail leaves after the request, never in it: the outbox row (`AccountMail`) is written as waiting in the save's
  transaction and handed to a background worker after the commit (core/accountmail.py:9-17, 452-466).

### Roles (the permission matrix)
- A role is a Django `Group`: a name and the ticked boxes of the matrix (core/forms.py:44-73). The areas and the
  actions each offers are data (config/access.py:7-184; core/access.py:43-62). Columns: Read, Create, Edit, Delete, and
  the row-wideners Crew, All production, Oversee, Everyone and Names on site where an area offers them (core/access.py:29-31).
- **Create, Edit and Delete include Read**: saving adds Read on the area (core/access.py:82-89, core/forms.py:70-73);
  the browser ticks it too (`data-requires`, core/forms.py:30-33). Names on site includes Read too; the other widening columns
  include nothing (core/access.py:34-40). Worked number: nine boxes ticked in `Story.chapter_00` are stored as eleven permissions.
- Only what the matrix offers can be saved (core/forms.py:62-65): a permission of no area (Users: Read) is refused on the
  field (walked in step 0.3).
- The name is stripped and unique ("Another role already uses this name.", core/forms.py:56, 67-68).
- What a role's Read also reaches is said under its area (`Area.note`, config/access.py:77-82, 127-133;
  core/tests_matrix_notes.py).
- Deleting a role deletes it outright (a `Group` is no audited model) and takes it off its people (README "Roles").

### Users
- Username (letters, digits, . + - _; **never an e-mail address**: "@" is refused on the form and by a `pre_save` of
  every account, `createsuperuser` included, and `check --database default` counts the old ones, core.W007; 12b-G1,
  core-fixes-6), first and last name, address, language, active, roles (core/forms.py `UserForm`; core/people.py
  `username_problem`, `refuse_address_username`).
- **An address belongs to one person**, compared case-insensitively; it may be left out (core/forms.py:123-128).
- **Nobody deactivates their own account** (core/forms.py:130-134).
- A new person is invited at the save: the invitation is written as waiting in the save's transaction and sent after
  the commit (core/resources.py:176-195). Without an address the person is created all the same and the admin is told
  that no invitation went out (core/resources.py:186-189).
- An invitation is refused, with the reason, for a person who has set a password, is inactive, has no address, or has
  one being sent right now (core/accountmail.py:614-626).
- The language chosen here is the language of the person's pages and mails (core/forms.py:86-90; core/language.py:26-33):
  a signed-in person's saved language wins over the browser's cookie.
- The Invitation column says where each person stands (core/accountmail.py:658-706, core/templatetags/accounts.py, templates/core/_invitation.html):
  password set (with when and through which link), not invited (inactive, no address, not yet), being sent, not sent
  with the reason, sent and not used, link expired, address changed since.

## 0.4 Numbers it computes

| Number | Rule | Code | Worked in |
|---|---|---|---|
| Permissions a role holds | ticked + Read of every area with a ticked Create/Edit/Delete | core/access.py:82-89 | step 0.3: 9 ticked, 11 held |
| Reset mails sent in an hour | at most 3 per account (setting) | core/accountmail.py:558-569 | step 0.7: 4 asked, 3 sent |
| A link's lifetime | `ACCOUNT_LINK_HOURS` × 3600 s (24 h) | config/settings.py:340 | core/tests_account_mail.py:91-92 |

## 0.5 What it logs (core.models.AuditLog)

The log is append-only (a database trigger), with two owner-approved exceptions that set the trigger aside inside their own
transaction: `manage.py erase_stranger_address` rewrites the Email, Sent to and Link sent to values of user entries on a
stranger's request (core/erasure.py:10, 519-546), and migration core 0011 (`core/migrations/_private.py`) converted
personal values to private ones. Both touch this chapter's own entries. Who reads them: every holder of Activity log:
Read, except the users' and the roles' entries (addresses, roles, "Sent to"), which are the platform admin's
(`audit.restrict`, core/apps.py; 0-G12), and HR's people entries, for holders of Everyone (hr/apps.py).

| Event | Entry | Code |
|---|---|---|
| Role created / changed / deleted | Created / Changed / Deleted, with the name and the permissions as "Area: read, create; ..." | core/resources.py:49-55, core/access.py:92-101 |
| User created / changed | Created / Changed, every form field (the language by its native name) | core/resources.py:168-174 |
| Invitation sent (each time) | Invited: by whom, to which address (never the link) | core/resources.py:197-206 |
| Invitation not sent | the platform's own row with the kind of failure | core/accountmail.py:496-516 |
| Password set through a link | Password set: by the person, "Link sent to" the address | core/views.py:30-36 |
| Password changed on the change page | Password set: by the person, "Changed" by the person, who typed the old one | core/views.py `ChangePasswordView` |
| Sign-in, sign-out, failed sign-in | nothing in the log: a row of `core_sign_ins`, shown on the person's page (0-G4) | core/signin.py |
| "Forgot your password?" asked, reset mail sent | **nothing** in the log: the `account_mails` row and the server's log only (GAPS 0-G13) | core/accountmail.py:572-585 |

Versions and conflicts: a `Group` and a `User` have no `version` column (they are Django's models, not
`AuditedModel`), so **two admins editing one role or one user at once: the last save wins, silently** (GAPS 0-G5). The
Users and Roles pages are the platform admin's alone, which keeps the risk small.

## 0.6 Both looks and three languages

- The sign-in, reset and set-password pages are the signed-out frame (`auth_base.html`), the same in both looks; the
  language follows the cookie, as nobody is signed in (core/language.py:1-4). Walked in en/nb/tr in step 0.2.
- New look (`?ui=next`): since newlook-reads-admin (main 92250002) the Users and Roles lists and the password change
  pages are drawn in the new look too: none of them is in the coverage test's GAPS any more
  (core/tests_newlook_coverage.py, `GAPS`).
- Three languages: every text in en, nb and tr (core/test_languages.py; the catalogs `locale/*/LC_MESSAGES/django.po`).
  An invitation is written in the language chosen for the person (step 0.4: the subject in Norwegian
  "Kontoen din i driftskonsollen: velg passord"), a reset mail in the language it was asked in.

## 0.7 Empty and error states

- Wrong username or password: the form again with Django's message, nobody signed in (step 0.2).
- A dead link: "This link no longer works", with a link to ask for a new one and to the sign-in page
  (core/tests_account_mail.py:64-73; step 0.5).
- A user without an address: "Not invited: no email address. Add one, then send the invitation." on the row
  (core/templatetags/accounts.py:43, drawn by templates/core/_invitation.html; step 0.8).
- A mail server that is down: the row says "Invitation not sent" with the server's own words or the platform's
  (core/accountmail.py:58-67).

## 0.8 Tests that hold the chapter

core/tests.py (sign-in, roles, users: lines 35-509), core/tests_signin.py (the wait after wrong passwords), core/tests_account_mail.py (invitation, reset, language,
the row, resend, set password), core/tests_routes.py (every route asks for sign-in and a right), core/test_languages.py,
core/tests_matrix_notes.py, and the walk `core/tests_e2e_ch00_01.py`.

## GAPS

Severity: **high** = a real farm can be hurt by it before go-live; **medium** = a weak point to close soon;
**low** = a missing comfort or a documentation matter.

| # | Severity | Gap | Where |
|---|---|---|---|
| 0-G1 | **high** unless a VPN (WireGuard) or Cloudflare Access with its own second factor is a required go-live step | **No second factor (2FA)** for any account, the platform admin included. Only a password; the wait after wrong passwords (0-G2), the proxy's rate limit and a VPN or Cloudflare Access in front are the protection; the deploy check refuses an address anyone on the internet may reach (`core.E011`) unless the farm says it means it (`PUBLIC_ACCESS_ACCEPTED=1`). The platform admin can, for example, switch off the default "No fresh value" alarm rules. | docs/ops/first-admin.md:14-18; templates/registration/login.html:9-14 (asserted in step 0.2: the form has `username` and `password` only) |
| 0-G2 | closed (audit) | There was no wait after failed sign-ins in the application itself. Now wrong passwords wait, 30 seconds growing to 15 minutes, on the console's sign-in and Django's admin's; a right password clears the count, and a browser the person has signed in on counts its own tries, so nobody else can keep them out of it. Figures in Platform settings › Sign-in. | core/signin.py, core/tests_signin.py |
| 0-G3 | closed (audit) | A password changed on the change page was not in the activity log (a password set through a link was), and the Users row kept saying "Password set <date of the link>" after a later change. The change is logged now and the row says when the person changed it. | core/views.py `ChangePasswordView`; core/accountmail.py `password_changed` |
| 0-G4 | closed (audit) | Sign-ins, wrong passwords, waits and sign-outs were kept nowhere. Now a table of their own (`core_sign_ins`), on the person's page, tab Sign-in, for the platform admin; not in the activity log, because it is never cleared: rows go after 365 days (Platform settings › Sign-in). | core/signin.py, core/models.py `SignIn` |
| 0-G5 | low | **Roles and users have no version**: two admins saving one role (or one user) at once, the second overwrites the first silently. Every other tab refuses a stale save. At most two platform admins, and both saves are logged with old and new values. | core/crud.py:1104-1116 (`versioned` only when the model has `version`); core/resources.py:19-21, 79-81 |
| 0-G6 | low | **A deleted role cannot be restored**: a `Group` is deleted outright, and its people lose it. The confirmation names them, each one's own History says it and the delete's entry carries "Users" (audit); what the role allowed is in the log's earlier entries. | core/resources.py:19-27; core/admin.py:75-77 |
| 0-G7 | low | **The platform admin is made on the command line only**; no page shows who holds it beyond the badge, nothing limits how many there are (docs say "at most two"), and `createsuperuser` may skip the password validators (0.3 Passwords). | docs/ops/first-admin.md:5-20; core/forms.py:80-83 |
| 0-G8 | closed (core-fixes-4) | **No idle session time-out**: Django's two weeks. A shared tablet on the floor stayed signed in as its last person, and records were written under that person's name for up to 14 days (a VPN does not help here). Now a session ends 8 hours after its last use (a shift) and 14 days after its sign-in whatever the use (REVIEW-06-08 M4); a tablet used by several people in one shift still writes under whoever signed in last: signing out between people stays a farm rule (2FA and per-person devices, 0-G1, are the stronger answer). | config/settings.py `SESSION_IDLE_MINUTES`, `SESSION_MAX_DAYS`; core/middleware.py `SessionTimeMiddleware` |
| 0-G9 | low | **The invite/member flow IS built** (the catalogue plan's note "invite/member flow not built" is out of date): create user → invitation mail → set password → sign in, resend, reset, deactivate, all walked in step 0.4-0.9. What is not built: self sign-up, an invitation that expires into a visible state other than the row's text, and an invitation by a non-admin (a team lead cannot invite their own staff). | core/resources.py:58-217; F:/dev/balik-notes/plan/BEHAVIOUR-CATALOGUE.md:11 |
| 0-G10 | closed | New look: the Users and Roles lists and the password pages were classic bodies in the new frame; newlook-reads-admin (main 92250002) drew them in the new look. | core/tests_newlook_coverage.py (`GAPS`) |
| 0-G12 | closed (audit) | User and role entries of the activity log (e-mail addresses, roles, "Sent to", "Link sent to") were readable by every holder of Activity log: Read. They are the platform admin's now. | core/apps.py, core/tests_scope.py `RestrictedLogTests` |
| 0-G13 | closed (audit) | A password reset request leaves no row in the activity log, on purpose: anybody at the sign-in page can ask for one, and the log can never be cleared. The mails sent to a person (when, to where, who asked, what became of each) are on their page, tab Sign-in, for the platform admin. | core/templatetags/accounts.py `mail_rows`; core/resources.py `UserResource.next_panels` |
| 0-G14 | low | **A password change or reset ends every other session of the account** (Django's session hash), which is right but not catalogued before nor asserted: the story checks only that the changing browser stays signed in. | Django `update_session_auth_hash` |
| 0-G15 | closed | The password change page had no proxy rate limit. It has the sign-in page's (`PROXY_SIGNIN_PER_MINUTE`). | deploy/proxy/templates/farm.conf.template |
| 0-G11 | low | Rule without a test before this branch: the password change page was only opened (GET), never posted (old password checked, new validated, session kept). Now walked in step 0.6. | core/tests.py:95-97 |
