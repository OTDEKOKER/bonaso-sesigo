"use client";

/**
 * Shows the review flag attached to an aggregate inside the review/correction
 * modal and drives its resolution:
 *   - the structured reason + severity + description the reviewer recorded,
 *   - the reviewer ↔ submitter discussion thread (comments), with an add box,
 *   - (when `allowAffirm`) a submitter "Confirm value is correct" action that
 *     sends the record back to review without changing the value.
 *
 * Self-contained leaf: it loads the flag for the given aggregate on demand
 * (GET /flags/?content_type=aggregate&object_id=…) so the big review-queue list
 * never has to join flags per row. Degrades silently if the flags module is
 * denied for the user (the panel simply shows nothing).
 */
import { useCallback, useEffect, useState } from "react";
import { MessageSquare, ShieldCheck } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { useToast } from "@/hooks/use-toast";
import { aggregatesService, flagsService } from "@/lib/api";
import type { Flag, FlagComment } from "@/lib/types";

const REASON_LABELS: Record<string, string> = {
  duplicate: "Possible duplicate",
  incorrect_data: "Incorrect data",
  suspicious: "Suspicious value",
  incomplete: "Incomplete data",
  other: "Flagged for review",
};

const SEVERITY_VARIANT: Record<string, "destructive" | "default" | "secondary"> = {
  critical: "destructive",
  high: "destructive",
  medium: "default",
  low: "secondary",
};

function reviewMeta(flag: Flag): { reason?: string; severity?: string } {
  const meta = (flag.metadata || {}) as { review?: { reason?: string; severity?: string } };
  return meta.review || {};
}

interface FlagResolutionPanelProps {
  aggregateId: string | number;
  /** Show the submitter "Confirm value is correct" action (correction view). */
  allowAffirm?: boolean;
  /** Called after an affirm succeeds so the parent can close + refresh. */
  onAffirmed?: () => void;
}

export function FlagResolutionPanel({
  aggregateId,
  allowAffirm = false,
  onAffirmed,
}: FlagResolutionPanelProps) {
  const { toast } = useToast();
  const [flag, setFlag] = useState<Flag | null>(null);
  const [comments, setComments] = useState<FlagComment[]>([]);
  const [loading, setLoading] = useState(true);
  const [commentDraft, setCommentDraft] = useState("");
  const [affirmNote, setAffirmNote] = useState("");
  const [busy, setBusy] = useState<"comment" | "affirm" | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      // Newest active flag for this record wins; fall back to the latest flag.
      const res = await flagsService.list({
        content_type: "aggregate",
        object_id: String(aggregateId),
        ordering: "-created_at",
        page_size: "20",
      } as Record<string, string>);
      const all = res.results || [];
      const active = all.find((f) => f.status === "open" || f.status === "in_progress");
      const chosen = active || all[0] || null;
      setFlag(chosen);
      setComments(chosen?.comments || []);
    } catch {
      // Flags module may be denied for this user — show nothing, don't error.
      setFlag(null);
    } finally {
      setLoading(false);
    }
  }, [aggregateId]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleAddComment = async () => {
    if (!flag || !commentDraft.trim()) return;
    setBusy("comment");
    try {
      const created = await flagsService.addComment(Number(flag.id), commentDraft.trim());
      setComments((prev) => [...prev, created]);
      setCommentDraft("");
    } catch {
      toast({ title: "Could not add comment", variant: "destructive" });
    } finally {
      setBusy(null);
    }
  };

  const handleAffirm = async () => {
    if (!affirmNote.trim()) {
      toast({
        title: "Add a short explanation",
        description: "Say why the value is correct before confirming.",
        variant: "destructive",
      });
      return;
    }
    setBusy("affirm");
    try {
      await aggregatesService.affirmCorrect(Number(aggregateId), affirmNote.trim());
      toast({
        title: "Sent back for review",
        description: "The record was returned to the reviewer with your explanation.",
      });
      setAffirmNote("");
      onAffirmed?.();
    } catch (err) {
      const detail =
        (err as { payload?: { detail?: string } })?.payload?.detail ||
        (err as Error)?.message ||
        "Please try again.";
      toast({ title: "Could not confirm", description: detail, variant: "destructive" });
    } finally {
      setBusy(null);
    }
  };

  if (loading || !flag) return null;

  const { reason, severity } = reviewMeta(flag);
  const reasonLabel = REASON_LABELS[reason || ""] || flag.title || "Flagged for review";
  const sev = (severity || flag.priority || "medium").toLowerCase();

  return (
    <section className="rounded-2xl border border-amber-300/70 bg-amber-50/60 p-5 shadow-sm dark:border-amber-500/40 dark:bg-amber-500/10">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant={SEVERITY_VARIANT[sev] || "default"} className="uppercase">
          {reasonLabel}
        </Badge>
        <span className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
          Severity: {sev}
        </span>
      </div>
      {flag.description ? (
        <p className="mt-3 text-sm leading-relaxed text-foreground">{flag.description}</p>
      ) : null}

      {/* Discussion thread */}
      <div className="mt-4 space-y-3">
        <div className="flex items-center gap-2 text-xs font-medium uppercase tracking-wide text-muted-foreground">
          <MessageSquare className="h-3.5 w-3.5" />
          Discussion {comments.length ? `(${comments.length})` : ""}
        </div>
        {comments.length ? (
          <ul className="space-y-2">
            {comments.map((c) => (
              <li key={c.id} className="rounded-lg border border-border bg-background/70 p-3 text-sm">
                <div className="mb-1 flex items-center justify-between gap-2 text-xs text-muted-foreground">
                  <span className="font-medium text-foreground">{c.created_by_name || "User"}</span>
                  <span>{c.created_at ? new Date(c.created_at).toLocaleString() : ""}</span>
                </div>
                <p className="whitespace-pre-wrap leading-relaxed">{c.content}</p>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">No comments yet.</p>
        )}
        <div className="flex flex-col gap-2 sm:flex-row">
          <Textarea
            value={commentDraft}
            onChange={(e) => setCommentDraft(e.target.value)}
            placeholder="Add a comment for the reviewer / submitter…"
            className="min-h-[60px] bg-background"
          />
          <Button
            variant="outline"
            onClick={handleAddComment}
            disabled={busy === "comment" || !commentDraft.trim()}
            className="sm:self-end"
          >
            {busy === "comment" ? "Adding…" : "Comment"}
          </Button>
        </div>
      </div>

      {/* Submitter affirm-correct */}
      {allowAffirm ? (
        <div className="mt-5 space-y-2 rounded-xl border border-border bg-background/70 p-4">
          <div className="flex items-center gap-2 text-sm font-medium">
            <ShieldCheck className="h-4 w-4 text-emerald-600" />
            The value is correct as submitted
          </div>
          <p className="text-xs text-muted-foreground">
            Use this when the figure is right and does not need changing. It goes back to the
            reviewer with your explanation — it is not approved automatically.
          </p>
          <Textarea
            value={affirmNote}
            onChange={(e) => setAffirmNote(e.target.value)}
            placeholder="Why is this value correct? (e.g. verified against the source register)"
            className="min-h-[60px] bg-background"
          />
          <Button
            onClick={handleAffirm}
            disabled={busy === "affirm" || !affirmNote.trim()}
          >
            {busy === "affirm" ? "Sending…" : "Confirm value is correct"}
          </Button>
        </div>
      ) : null}
    </section>
  );
}

export default FlagResolutionPanel;
