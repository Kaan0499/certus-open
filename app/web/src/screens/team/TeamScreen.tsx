import { useCallback, useEffect, useState } from 'react';
import {
  Calculator,
  ClipboardCheck,
  ShieldCheck,
  TriangleAlert,
  UserRoundPlus,
} from 'lucide-react';
import {
  ApiError,
  createTeamInvite,
  fetchTeamInvites,
  fetchTeamMembers,
  revokeTeamInvite,
  updateTeamMember,
} from '@/api';
import type {
  TeamInvite,
  TeamInviteCreated,
  TeamMember,
  TeamMembersResponse,
  TeamRole,
} from '@/api/types';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Card, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Select } from '@/components/ui/select';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { formatDate } from '@/lib/format';
import { germanError, t } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import { ErrorBanner, SkeletonRows } from '@/screens/review/ReviewShared';

const ROLE_OPTIONS: TeamRole[] = ['admin', 'reviewer', 'estimator'];

function roleLabel(role: TeamRole): string {
  return t(`team.role.${role}` as const);
}

/** Role chip: tint + icon + label (never color alone), one tint family. */
function RoleChip({ role }: { role: TeamRole }) {
  const Icon = role === 'admin' ? ShieldCheck : role === 'reviewer' ? ClipboardCheck : Calculator;
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-sm px-1.5 py-0.5 text-xs font-medium',
        role === 'admin' && 'bg-brand-bg text-brand',
        role === 'reviewer' && 'bg-ok-bg text-ok',
        role === 'estimator' && 'bg-info-bg text-info',
      )}
    >
      <Icon size={12} aria-hidden className="shrink-0" />
      {roleLabel(role)}
    </span>
  );
}

function StatusChip({ active }: { active: boolean }) {
  return active ? (
    <span className="inline-flex items-center gap-1 rounded-sm bg-ok-bg px-1.5 py-0.5 text-xs font-medium text-ok">
      {t('team.status.active')}
    </span>
  ) : (
    <span className="inline-flex items-center gap-1 rounded-sm bg-warn-bg px-1.5 py-0.5 text-xs font-medium text-warn">
      <TriangleAlert className="size-3 shrink-0" aria-hidden />
      {t('team.status.deactivated')}
    </span>
  );
}

function inviteStatusLabel(status: string): string {
  if (status === 'accepted') return t('team.invites.status.accepted');
  if (status === 'revoked') return t('team.invites.status.revoked');
  return t('team.invites.status.pending');
}

interface LoadError {
  message: string;
  detail: string | null;
  status: number;
}

function toLoadError(err: unknown): LoadError {
  // Dead/unreachable server: an honest German message instead of a generic
  // "unexpected error" (same posture as the billing screen).
  if (err instanceof ApiError && err.status === 0) {
    return { message: t('common.backendUnavailable'), detail: err.message, status: 0 };
  }
  const mapped = germanError(err);
  const status = err instanceof ApiError ? err.status : 0;
  return { message: mapped.message, detail: mapped.detail, status };
}

/**
 * Team & Rollen (Phase B2): the org's members ledger and the invite flow.
 * ADMIN-only surface (the server 403s everyone else, the screen answers a
 * 403 response with an honest blankslate). Swiss Ledger register: hairline
 * table, role chips as tint + icon + label, quiet actions.
 */
export function TeamScreen() {
  const [members, setMembers] = useState<TeamMember[] | null>(null);
  const [invites, setInvites] = useState<TeamInvite[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<LoadError | null>(null);
  const [inviteOpen, setInviteOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<{ message: string; detail: string | null } | null>(
    null,
  );

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [m, i] = await Promise.all([fetchTeamMembers(), fetchTeamInvites()]);
      setMembers((m as TeamMembersResponse).members);
      setInvites(i.invites);
    } catch (err) {
      setError(toLoadError(err));
      setMembers(null);
      setInvites(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function handleRoleChange(member: TeamMember, role: TeamRole) {
    setActionError(null);
    setNotice(null);
    try {
      const updated = await updateTeamMember(member.id, { role });
      setMembers((rows) => rows?.map((m) => (m.id === updated.id ? updated : m)) ?? null);
      setNotice(t('team.role.changed'));
    } catch (err) {
      setActionError(germanError(err));
    }
  }

  async function handleDeactivate(member: TeamMember) {
    setActionError(null);
    setNotice(null);
    try {
      const updated = await updateTeamMember(member.id, { is_active: false });
      setMembers((rows) => rows?.map((m) => (m.id === updated.id ? updated : m)) ?? null);
      setNotice(t('team.deactivate.done'));
    } catch (err) {
      setActionError(germanError(err));
    }
  }

  async function handleRevoke(invite: TeamInvite) {
    setActionError(null);
    setNotice(null);
    try {
      await revokeTeamInvite(invite.id);
      setInvites(
        (rows) =>
          rows?.map((i) => (i.id === invite.id ? { ...i, status: 'revoked' as const } : i)) ?? null,
      );
      setNotice(t('team.invites.revoked'));
    } catch (err) {
      setActionError(germanError(err));
    }
  }

  function handleInvited(created: TeamInviteCreated) {
    setInvites((rows) => [created.invite, ...(rows ?? [])]);
    setNotice(t('team.invite.created'));
  }

  const forbidden = error !== null && error.status === 403;

  return (
    <div className="grid gap-4">
      <header className="grid gap-1">
        <h1 className="font-display text-xl font-semibold text-ink">{t('team.title')}</h1>
        <p className="text-[13px] text-ink-2">{t('team.subtitle')}</p>
      </header>

      {forbidden ? (
        <Card className="mx-auto w-full max-w-xl" data-testid="team-403">
          <CardHeader className="grid justify-items-center gap-2 px-6 py-14 text-center">
            <ShieldCheck className="size-6 text-ink-3" aria-hidden />
            <CardTitle className="font-display text-lg font-semibold text-ink">
              {t('team.403.title')}
            </CardTitle>
            <CardDescription className="text-sm text-ink-2">{t('team.403.desc')}</CardDescription>
          </CardHeader>
        </Card>
      ) : (
        <>
          {notice && (
            <Alert className="border-ok-bg bg-ok-bg" data-testid="team-notice">
              <AlertTitle className="text-ok">{notice}</AlertTitle>
            </Alert>
          )}
          {actionError && <ErrorBanner message={actionError.message} detail={actionError.detail} />}

          <MembersCard
            members={members}
            loading={loading}
            error={error}
            onRetry={() => void load()}
            onInvite={() => setInviteOpen(true)}
            onRoleChange={handleRoleChange}
            onDeactivate={handleDeactivate}
          />

          <InvitesCard
            invites={invites}
            loading={loading}
            error={error}
            onRetry={() => void load()}
            onInvite={() => setInviteOpen(true)}
            onRevoke={handleRevoke}
          />

          <InviteDialog open={inviteOpen} onOpenChange={setInviteOpen} onInvited={handleInvited} />
        </>
      )}
    </div>
  );
}

function MembersCard({
  members,
  loading,
  error,
  onRetry,
  onInvite,
  onRoleChange,
  onDeactivate,
}: {
  members: TeamMember[] | null;
  loading: boolean;
  error: LoadError | null;
  onRetry: () => void;
  onInvite: () => void;
  onRoleChange: (member: TeamMember, role: TeamRole) => void;
  onDeactivate: (member: TeamMember) => void;
}) {
  return (
    <Card className="overflow-hidden border-rule bg-surface">
      <CardHeader className="flex-row items-center justify-between space-y-0 px-4 py-3">
        <div className="grid gap-0.5">
          <CardTitle className="font-display text-[13px] font-semibold text-ink">
            {t('team.members.title')}
          </CardTitle>
          <CardDescription className="text-xs text-ink-2">{t('team.members.desc')}</CardDescription>
        </div>
        <Button size="sm" onClick={onInvite}>
          <UserRoundPlus size={16} aria-hidden className="mr-1.5" />
          {t('team.invite.button')}
        </Button>
      </CardHeader>

      {loading && members === null ? (
        <Table aria-busy="true">
          <TableBody>
            <SkeletonRows rows={3} cols={5} />
          </TableBody>
        </Table>
      ) : error && members === null ? (
        <div className="px-4 pb-3">
          <ErrorBanner message={error.message} detail={error.detail} onRetry={onRetry} />
        </div>
      ) : !members || members.length === 0 ? (
        <div className="grid justify-items-center gap-2 px-4 py-12 text-center">
          <p className="font-display text-base font-semibold text-ink">{t('team.members.empty')}</p>
          <Button size="sm" variant="outline" onClick={onInvite}>
            {t('team.invite.button')}
          </Button>
        </div>
      ) : (
        <Table aria-label={t('team.members.title')}>
          <TableHeader>
            <TableRow>
              <TableHead scope="col" className="h-9">
                {t('team.col.name')}
              </TableHead>
              <TableHead scope="col" className="h-9">
                {t('team.col.email')}
              </TableHead>
              <TableHead scope="col" className="h-9">
                {t('team.col.role')}
              </TableHead>
              <TableHead scope="col" className="h-9">
                {t('team.col.status')}
              </TableHead>
              <TableHead scope="col" className="h-9">
                {t('team.col.actions')}
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {members.map((m) => (
              <MemberRow
                key={m.id}
                member={m}
                onRoleChange={onRoleChange}
                onDeactivate={onDeactivate}
              />
            ))}
          </TableBody>
        </Table>
      )}
    </Card>
  );
}

function MemberRow({
  member,
  onRoleChange,
  onDeactivate,
}: {
  member: TeamMember;
  onRoleChange: (member: TeamMember, role: TeamRole) => void;
  onDeactivate: (member: TeamMember) => void;
}) {
  const [confirmOpen, setConfirmOpen] = useState(false);
  return (
    <TableRow className="hover:bg-accent/50">
      <TableCell className="px-2 py-1.5 font-medium">{member.name || '—'}</TableCell>
      <TableCell className="px-2 py-1.5 text-[12px] text-ink-2">{member.email}</TableCell>
      <TableCell className="px-2 py-1.5">
        <RoleChip role={member.role} />
      </TableCell>
      <TableCell className="px-2 py-1.5">
        <StatusChip active={member.is_active} />
      </TableCell>
      <TableCell className="px-2 py-1.5">
        <div className="flex items-center gap-2">
          <Select
            aria-label={`${t('team.col.role')}: ${member.email}`}
            className="w-32"
            value={member.role}
            onChange={(e) => onRoleChange(member, e.target.value as TeamRole)}
            disabled={!member.is_active}
          >
            {ROLE_OPTIONS.map((r) => (
              <option key={r} value={r}>
                {roleLabel(r)}
              </option>
            ))}
          </Select>
          {member.is_active && (
            <Button variant="ghost" size="sm" onClick={() => setConfirmOpen(true)}>
              {t('team.deactivate.button')}
            </Button>
          )}
        </div>
        <DeactivateConfirm
          member={member}
          open={confirmOpen}
          onOpenChange={setConfirmOpen}
          onConfirm={() => {
            setConfirmOpen(false);
            onDeactivate(member);
          }}
        />
      </TableCell>
    </TableRow>
  );
}

function DeactivateConfirm({
  member,
  open,
  onOpenChange,
  onConfirm,
}: {
  member: TeamMember;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onConfirm: () => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="font-display text-lg">{t('team.deactivate.title')}</DialogTitle>
          <DialogDescription>{t('team.deactivate.desc')}</DialogDescription>
        </DialogHeader>
        <p className="rounded-sm bg-accent px-3 py-2 text-[13px]">
          <span className="font-medium">{member.name || member.email}</span>{' '}
          <span className="data-number text-ink-3">{member.email}</span>
        </p>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            {t('common.cancel')}
          </Button>
          <Button variant="destructive" onClick={onConfirm}>
            {t('team.deactivate.confirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function InvitesCard({
  invites,
  loading,
  error,
  onRetry,
  onInvite,
  onRevoke,
}: {
  invites: TeamInvite[] | null;
  loading: boolean;
  error: LoadError | null;
  onRetry: () => void;
  onInvite: () => void;
  onRevoke: (invite: TeamInvite) => void;
}) {
  return (
    <Card className="overflow-hidden border-rule bg-surface">
      <CardHeader className="px-4 py-3">
        <CardTitle className="font-display text-[13px] font-semibold text-ink">
          {t('team.invites.title')}
        </CardTitle>
        <CardDescription className="text-xs text-ink-2">{t('team.invites.desc')}</CardDescription>
      </CardHeader>

      {loading && invites === null ? (
        <Table aria-busy="true">
          <TableBody>
            <SkeletonRows rows={2} cols={4} />
          </TableBody>
        </Table>
      ) : error && invites === null ? (
        <div className="px-4 pb-3">
          <ErrorBanner message={error.message} detail={error.detail} onRetry={onRetry} />
        </div>
      ) : !invites || invites.length === 0 ? (
        <div className="grid justify-items-center gap-2 px-4 py-10 text-center">
          <p className="font-display text-sm font-semibold text-ink">{t('team.invites.empty')}</p>
          <Button size="sm" variant="outline" className="mt-1" onClick={onInvite}>
            {t('team.invite.button')}
          </Button>
        </div>
      ) : (
        <Table aria-label={t('team.invites.title')}>
          <TableHeader>
            <TableRow>
              <TableHead scope="col" className="h-9">
                {t('team.col.email')}
              </TableHead>
              <TableHead scope="col" className="h-9">
                {t('team.col.role')}
              </TableHead>
              <TableHead scope="col" className="h-9">
                {t('team.col.status')}
              </TableHead>
              <TableHead scope="col" className="h-9">
                {t('team.col.created')}
              </TableHead>
              <TableHead scope="col" className="h-9">
                {t('team.col.expires')}
              </TableHead>
              <TableHead scope="col" className="h-9">
                {t('team.col.actions')}
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {invites.map((i) => (
              <TableRow key={i.id} className="hover:bg-accent/50">
                <TableCell className="px-2 py-1.5 text-[12px]">{i.email}</TableCell>
                <TableCell className="px-2 py-1.5">
                  <RoleChip role={i.role} />
                </TableCell>
                <TableCell className="px-2 py-1.5 text-[12px]">
                  {inviteStatusLabel(i.status)}
                </TableCell>
                <TableCell className="data-number px-2 py-1.5 text-[12px] text-ink-2">
                  {formatDate(i.created_at)}
                </TableCell>
                <TableCell className="data-number px-2 py-1.5 text-[12px] text-ink-2">
                  {formatDate(i.expires_at)}
                </TableCell>
                <TableCell className="px-2 py-1.5">
                  {i.status === 'pending' && (
                    <Button variant="ghost" size="sm" onClick={() => onRevoke(i)}>
                      {t('team.invites.revoke')}
                    </Button>
                  )}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </Card>
  );
}

function InviteDialog({
  open,
  onOpenChange,
  onInvited,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onInvited: (created: TeamInviteCreated) => void;
}) {
  const [email, setEmail] = useState('');
  const [role, setRole] = useState<TeamRole>('estimator');
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [apiError, setApiError] = useState<{ message: string; detail: string | null } | null>(null);
  const [saving, setSaving] = useState(false);
  const [created, setCreated] = useState<TeamInviteCreated | null>(null);

  useEffect(() => {
    if (open) {
      setEmail('');
      setRole('estimator');
      setFieldError(null);
      setApiError(null);
      setSaving(false);
      setCreated(null);
    }
  }, [open]);

  async function handleSubmit() {
    const value = email.trim();
    if (!/^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/.test(value)) {
      setFieldError(t('team.invite.err.email'));
      return;
    }
    setFieldError(null);
    setSaving(true);
    setApiError(null);
    try {
      const result = await createTeamInvite({ email: value, role });
      setCreated(result);
      onInvited(result);
    } catch (err) {
      setApiError(germanError(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={(next) => !saving && onOpenChange(next)}>
      <DialogContent className="sm:max-w-md" data-testid="team-invite-dialog">
        {created ? (
          <>
            <DialogHeader>
              <DialogTitle className="font-display text-lg">{t('team.invite.created')}</DialogTitle>
              <DialogDescription>{t('team.invite.createdHint')}</DialogDescription>
            </DialogHeader>
            <input
              readOnly
              value={created.accept_url}
              data-testid="team-invite-link"
              aria-label={t('team.invite.createdHint')}
              onFocus={(e) => e.currentTarget.select()}
              className="data-number h-9 w-full rounded-md border border-rule bg-accent px-3 text-[12px] text-ink"
            />
            <DialogFooter>
              <Button onClick={() => onOpenChange(false)}>{t('common.close')}</Button>
            </DialogFooter>
          </>
        ) : (
          <>
            <DialogHeader>
              <DialogTitle className="font-display text-lg">{t('team.invite.title')}</DialogTitle>
              <DialogDescription>{t('team.invite.desc')}</DialogDescription>
            </DialogHeader>
            <form
              className="grid gap-3"
              onSubmit={(e) => {
                e.preventDefault();
                void handleSubmit();
              }}
            >
              <div className="grid gap-1.5">
                <Label htmlFor="team-invite-email" className="text-[13px]">
                  {t('team.invite.email')}
                </Label>
                <Input
                  id="team-invite-email"
                  type="email"
                  placeholder="name@firma.example.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  aria-invalid={Boolean(fieldError)}
                  autoFocus
                />
                {fieldError && <p className="text-[11px] text-ko">{fieldError}</p>}
              </div>
              <div className="grid gap-1.5">
                <Label htmlFor="team-invite-role" className="text-[13px]">
                  {t('team.invite.role')}
                </Label>
                <Select
                  id="team-invite-role"
                  value={role}
                  onChange={(e) => setRole(e.target.value as TeamRole)}
                >
                  {ROLE_OPTIONS.map((r) => (
                    <option key={r} value={r}>
                      {roleLabel(r)}
                    </option>
                  ))}
                </Select>
              </div>
              {apiError && (
                <Alert variant="destructive">
                  <TriangleAlert className="size-4" aria-hidden />
                  <AlertTitle>{apiError.message}</AlertTitle>
                  {apiError.detail && (
                    <AlertDescription className="font-mono text-[12px] break-all">
                      {apiError.detail}
                    </AlertDescription>
                  )}
                </Alert>
              )}
              <DialogFooter>
                <Button
                  type="button"
                  variant="outline"
                  disabled={saving}
                  onClick={() => onOpenChange(false)}
                >
                  {t('common.cancel')}
                </Button>
                <Button type="submit" disabled={saving}>
                  {saving ? t('team.invite.sending') : t('team.invite.submit')}
                </Button>
              </DialogFooter>
            </form>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
