"""Every route. tests/test_access_matrix.py fails when a route here is missing from its table."""

from django.contrib import admin
from django.contrib.auth.views import LogoutView
from django.urls import path

from web import views_papers as papers
from web import views_shared as shared
from web import views_tasks as tasks
from web import views_venues as venues

urlpatterns = [
    path("login", shared.Login.as_view(), name="login"),
    path("logout", LogoutView.as_view(), name="logout"),
    path("signup", shared.SignUp.as_view(), name="signup"),
    path("password", shared.PasswordLink.as_view(), name="password_link"),
    path("password/sent", shared.PasswordLinkSent.as_view(), name="password_link_sent"),
    path("password/<uidb64>/<token>", shared.SetPassword.as_view(), name="set_password"),
    path("security", shared.ChangePassword.as_view(), name="security"),
    path("preview", shared.preview, name="preview"),
    path("people/search", shared.people_search, name="people_search"),
    path("admin/", admin.site.urls),
    #
    path("tasks", tasks.tasks, name="tasks"),
    path("notifications", tasks.notifications, name="notifications"),
    path("notifications/read", tasks.notifications_read, name="notifications_read"),
    path("activity", tasks.activity, name="activity"),
    path("search", tasks.search, name="search"),
    path("health", tasks.health, name="health"),
    #
    path("", venues.home, name="home"),
    path("venues", venues.venue_list, name="venues"),
    path("venues/series/<path:series>", venues.series, name="venue_series"),
    path("venues/<int:venue_id>", venues.venue, name="venue"),
    path("papers/new", venues.paper_new, name="paper_new"),
    #
    path("venues/<int:venue_id>/authors", papers.author_console, name="author_console"),
    path("venues/<int:venue_id>/reviewers", papers.reviewer_console, name="reviewer_console"),
    path("venues/other/authors", papers.author_console, name="other_author_console"),
    path("venues/other/reviewers", papers.reviewer_console, name="other_reviewer_console"),
    path("papers/<int:paper_id>", papers.forum, name="forum"),
    path("papers/<int:paper_id>/people", papers.people, name="paper_people"),
    path("papers/<int:paper_id>/log", papers.access_log, name="paper_log"),
    path("papers/<int:paper_id>/invite", papers.invite, name="paper_invite"),
    path("papers/<int:paper_id>/coauthors", papers.coauthors, name="paper_coauthors"),
    path("papers/<int:paper_id>/deadline", papers.deadline, name="paper_deadline"),
    path("papers/<int:paper_id>/drafts", papers.draft_upload, name="draft_upload"),
    path("papers/<int:paper_id>/close", papers.close, name="paper_close"),
    path("participants/<int:participant_id>/respond", papers.respond, name="respond"),
    path("participants/<int:participant_id>/remove", papers.remove, name="remove"),
    path("participants/<int:participant_id>/review", papers.review, name="review"),
    path("participants/<int:participant_id>/reveal", papers.reveal, name="reveal"),
    path("drafts/<int:draft_id>", papers.draft, name="draft"),
    path("drafts/<int:draft_id>/file", papers.draft_file, name="draft_file"),
    path("drafts/<int:draft_id>/access", papers.draft_access, name="draft_access"),
    path("drafts/<int:draft_id>/highlights", papers.highlight_add, name="highlight_add"),
    path("highlights/<int:highlight_id>/delete", papers.highlight_delete, name="highlight_delete"),
    path("reviews/<int:review_id>/replies", papers.reply, name="reply"),
    path("profile", papers.profile, name="profile"),
    path("profile/edit", papers.profile_edit, name="profile_edit"),
    path("profile/<int:person_id>", papers.person, name="person"),
    path("lab", papers.lab, name="lab"),
    path("lab/<int:lab_id>/schedule", papers.lab_schedule, name="lab_schedule"),
    path("lab/people/<int:person_id>/quota", papers.lab_quota, name="lab_quota"),
]
