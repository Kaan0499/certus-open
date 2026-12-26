import { useState } from 'react';
import { Menu } from 'lucide-react';
import { t } from '@/lib/i18n';
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from '@/components/ui/dialog';
import { Wordmark } from '@/components/brand/Wordmark';
import { NavGroups } from '@/components/shell/SidebarNav';

/**
 * MobileNav — the navigation drawer for widths below lg, where the sidebar is
 * hidden. A 44px hamburger in the TopBar opens a left slide-over built on the
 * Radix Dialog wrapper: overlay is ink/40, Esc closes, focus is trapped and
 * restored by Radix. The nav tree (groups, labels, icons, active state) comes
 * from the shared NavGroups in SidebarNav — one source, no drift.
 */
export function MobileNav() {
  const [open, setOpen] = useState(false);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <button
          type="button"
          aria-label={t('nav.menuOpen')}
          className="focus-ring inline-flex size-[44px] shrink-0 items-center justify-center rounded-sm text-ink transition-colors hover:bg-accent lg:hidden"
        >
          <Menu className="size-5" aria-hidden />
        </button>
      </DialogTrigger>
      <DialogContent
        aria-label={t('nav.aria.main')}
        aria-describedby={undefined}
        className="left-0 top-0 flex h-full max-w-none w-72 translate-x-0 translate-y-0 flex-col rounded-none rounded-r-xl border-0 border-r bg-surface p-0 shadow-popover"
      >
        <DialogTitle className="sr-only">{t('nav.aria.main')}</DialogTitle>
        <div className="hairline-b px-4 py-4">
          <Wordmark />
        </div>
        <nav aria-label={t('nav.aria.main')} className="min-h-0 flex-1 overflow-y-auto px-2 pb-4">
          <NavGroups onNavigate={() => setOpen(false)} />
        </nav>
      </DialogContent>
    </Dialog>
  );
}
