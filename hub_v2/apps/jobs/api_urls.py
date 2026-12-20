from django.urls import path

from apps.combat.training import RaidTrainingView

from .api.transport import JobClaimView, ManualAnswerView, ManualNextView

from .api.agent import (
    ActiveSpyTargetsView,
    ConstructionReservationSyncView,
    ConstructionReservationsView,
    ConstructionSupportView,
    GameAccountLoginCooldownView,
    JobLogView,
    JobStatusReadView,
    NotifyParentView,
    RaidShareView,
    ShipsHeldView,
    RetimeRootFollowupJobView,
    JobStatusView,
    RescheduleJobView,
    SpawnJobView,
)

app_name = "agent-jobs"

urlpatterns = [
    path("jobs/<uuid:job_id>/raid-training/", RaidTrainingView.as_view(), name="raid-training"),
    # N-106 3b-2: agents over HTTPS only
    path("jobs/claim/", JobClaimView.as_view(), name="claim"),
    path("manual/next/", ManualNextView.as_view(), name="manual-next"),
    path("manual/answer/", ManualAnswerView.as_view(), name="manual-answer"),
    path("jobs/<uuid:job_id>/status/", JobStatusView.as_view(), name="status"),
    path("jobs/<uuid:job_id>/logs/", JobLogView.as_view(), name="logs"),
    path("jobs/<uuid:job_id>/reschedule/", RescheduleJobView.as_view(), name="reschedule"),
    path("jobs/retime-followup/", RetimeRootFollowupJobView.as_view(), name="retime-followup"),
    path("jobs/<uuid:job_id>/spawn/", SpawnJobView.as_view(), name="spawn"),
    path("jobs/<uuid:job_id>/info/", JobStatusReadView.as_view(), name="info"),
    path("jobs/<uuid:job_id>/raid-share/", RaidShareView.as_view(), name="raid-share"),
    path("ships/held/", ShipsHeldView.as_view(), name="ships-held"),
    path("jobs/<uuid:job_id>/construction-support/", ConstructionSupportView.as_view(), name="construction-support"),
    path("jobs/<uuid:job_id>/construction-reservations/sync/", ConstructionReservationSyncView.as_view(), name="construction-reservations-sync"),
    path("game-accounts/<uuid:game_account_id>/construction-reservations/", ConstructionReservationsView.as_view(), name="construction-reservations"),
    path("game-accounts/<uuid:game_account_id>/login-cooldown/", GameAccountLoginCooldownView.as_view(), name="login-cooldown"),
    path("jobs/<uuid:job_id>/notify/", NotifyParentView.as_view(), name="notify"),
    path("jobs/active-spy-targets/", ActiveSpyTargetsView.as_view(), name="active-spy-targets"),
]
