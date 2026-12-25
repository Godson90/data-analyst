"use client";

import { useState, useTransition } from "react";
import { toast } from "sonner";
import { addNote } from "@/app/actions";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import type { Note } from "@/lib/api";
import { timeAgo } from "@/lib/format";

export const NOTE_MAX = 2000;

/** Case notes, newest first. Notes are additive and audited, so there is no undo. */
export function NotesPanel({
  caseId,
  notes,
  names,
  canWrite,
}: {
  caseId: string;
  notes: Note[];
  /** user id to display name */
  names: Record<string, string>;
  canWrite: boolean;
}) {
  const [text, setText] = useState("");
  const [saving, startSaving] = useTransition();
  const newestFirst = [...notes].sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));

  function save() {
    const body = text.trim();
    if (!body) return;
    startSaving(async () => {
      const result = await addNote(caseId, body);
      if (result.ok) setText("");
      else toast.error(result.message);
    });
  }

  return (
    <Card size="sm" className="min-w-0">
      <CardHeader>
        <CardTitle>Notes</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        {canWrite && (
          <form
            className="space-y-2"
            onSubmit={(e) => {
              e.preventDefault();
              save();
            }}
          >
            <Textarea
              aria-label="New note"
              placeholder="Add a note (saved to the audit log)"
              value={text}
              maxLength={NOTE_MAX}
              rows={2}
              disabled={saving}
              onChange={(e) => setText(e.target.value)}
              className="max-h-48 break-words"
            />
            <div className="flex justify-end">
              <Button type="submit" size="sm" disabled={saving || text.trim() === ""}>
                Add note
              </Button>
            </div>
          </form>
        )}
        {newestFirst.length === 0 ? (
          <p className="text-sm text-muted-foreground">No notes yet.</p>
        ) : (
          <ul className="space-y-3">
            {newestFirst.map((n, i) => (
              <li key={`${n.created_at}-${i}`} className="text-sm">
                <p className="text-muted-foreground">
                  <span className="font-medium text-foreground">{names[n.author] ?? n.author}</span> ·{" "}
                  <time dateTime={n.created_at} title={n.created_at}>
                    {timeAgo(n.created_at)}
                  </time>
                </p>
                <p className="mt-0.5 whitespace-pre-wrap break-words">{n.text}</p>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
