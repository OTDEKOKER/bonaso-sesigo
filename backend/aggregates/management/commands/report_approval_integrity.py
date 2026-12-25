"""Read-only approval-integrity report.

Counts, across approved aggregates:
  * approved records that still carry a standing (open/in-progress) flag;
  * approved records with no reviewer recorded;
  * approved records whose reviewer is also the submitter / last value-changer.

This command NEVER modifies data. Do not run it against production without
clearance — on large datasets the audit-trail scan can be heavy on a small host.

    python manage.py report_approval_integrity
    python manage.py report_approval_integrity --project 3
"""
from __future__ import annotations

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Report aggregate approval-integrity issues (read-only; never writes)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--project", type=int, default=None,
            help="Limit the report to one project id.",
        )

    def handle(self, *args, **options):
        from flags.models import Flag

        from aggregates.approval import submitter_ids_for
        from aggregates.models import Aggregate

        approved = Aggregate.objects.filter(status="approved")
        if options.get("project"):
            approved = approved.filter(project_id=options["project"])

        approved_ids = list(approved.values_list("id", flat=True))
        approved_id_strs = {str(i) for i in approved_ids}

        standing_flag_obj_ids = set(
            Flag.objects.filter(
                content_type="aggregate",
                object_id__in=list(approved_id_strs),
                status__in=["open", "in_progress"],
            ).values_list("object_id", flat=True)
        )
        with_flags = len(standing_flag_obj_ids & approved_id_strs)

        no_reviewer = approved.filter(reviewed_by__isnull=True).count()

        submitters = submitter_ids_for(approved_ids)
        self_approved = sum(
            1
            for agg_id, reviewer_id in approved.values_list("id", "reviewed_by_id")
            if reviewer_id and reviewer_id in submitters.get(agg_id, set())
        )

        scope = f" (project {options['project']})" if options.get("project") else ""
        self.stdout.write(f"Approval integrity report{scope}")
        self.stdout.write(f"  approved records:                                 {len(approved_ids)}")
        self.stdout.write(f"  …with a standing (open/in-progress) flag:         {with_flags}")
        self.stdout.write(f"  …with no reviewer recorded:                       {no_reviewer}")
        self.stdout.write(f"  …approved by their own submitter/last-changer:    {self_approved}")
