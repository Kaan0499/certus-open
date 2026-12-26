import { t } from '@/lib/i18n';

/**
 * The Certus wordmark as used in the shell chrome (SidebarNav, TopBar):
 * small brand square + tracked uppercase CERTUS + "Angebotskalkulation"
 * subtitle. The centered variant anchors the entry screens (Login,
 * Register, Onboarding) which render outside the app shell.
 */
export function Wordmark() {
  return (
    <div className="flex flex-col items-center gap-1.5">
      <div className="flex items-center gap-2">
        <span aria-hidden className="size-2 rounded-[2px] bg-brand" />
        <span className="font-display text-base font-semibold tracking-[0.2em] text-ink uppercase">
          {t('app.name')}
        </span>
      </div>
      <p className="text-sm text-ink-3">{t('app.subtitle')}</p>
    </div>
  );
}
