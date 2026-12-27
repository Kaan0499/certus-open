import { NavLink } from 'react-router-dom';
import {
  BarChart3,
  BookOpen,
  Calculator,
  ClipboardCheck,
  ClipboardList,
  CreditCard,
  Factory,
  Home,
  ListChecks,
  Mail,
  Radar,
  ScrollText,
  Table2,
  Upload,
  Users,
  Workflow,
  type LucideIcon,
} from 'lucide-react';
import { LanguageSwitch } from '@/components/shell/LanguageSwitch';
import { useDemoMode } from '@/hooks/useDemoMode';
import { t, type DeKey } from '@/lib/i18n';
import { cn } from '@/lib/utils';

export interface NavItemDef {
  to: string;
  labelKey: DeKey;
  icon: LucideIcon;
}

export interface NavGroup {
  labelKey: DeKey;
  items: NavItemDef[];
}

/**
 * The ONE navigation source: consumed by the desktop sidebar (lg+) and the
 * mobile drawer (<lg). Labels resolve through the frozen nav.* i18n keys,
 * icons are the single lucide family. Reduced for pilot demos: the core
 * customer path is always visible; everything else collapses under "Mehr".
 */
export const NAV_GROUPS: NavGroup[] = [
  {
    labelKey: 'nav.group.workspace',
    items: [
      { to: '/home', labelKey: 'nav.home', icon: Home },
      { to: '/tenders', labelKey: 'nav.myTenders', icon: ClipboardList },
      { to: '/upload', labelKey: 'nav.upload', icon: Upload },
      { to: '/pipeline', labelKey: 'nav.pipeline', icon: Workflow },
      { to: '/review', labelKey: 'nav.review', icon: ClipboardCheck },
      { to: '/preisspiegel', labelKey: 'nav.preisspiegel', icon: Table2 },
      { to: '/pricing', labelKey: 'nav.pricing', icon: Calculator },
    ],
  },
  {
    labelKey: 'nav.group.more',
    items: [
      { to: '/market', labelKey: 'nav.market', icon: BarChart3 },
      { to: '/discovery', labelKey: 'nav.discovery', icon: Radar },
      { to: '/suppliers', labelKey: 'nav.suppliers', icon: Factory },
      { to: '/outreach', labelKey: 'nav.outreach', icon: Mail },
      { to: '/compliance', labelKey: 'nav.compliance', icon: ListChecks },
      { to: '/audit', labelKey: 'nav.audit', icon: ScrollText },
      { to: '/billing', labelKey: 'nav.billing', icon: CreditCard },
      { to: '/team', labelKey: 'nav.team', icon: Users },
      { to: '/guide', labelKey: 'nav.guide', icon: BookOpen },
    ],
  },
];

/** Need live tender data or a payment account, which a local demo does not have. */
const NOT_IN_DEMO = new Set(['/market', '/discovery', '/billing']);

/**
 * Shared nav tree: tiny uppercase group eyebrows, sentence-case German items.
 * The active item carries the single brand accent: a 2px brand rail on
 * brand-bg. `onNavigate` lets overlays (mobile drawer) close after navigating.
 */
export function NavGroups({ onNavigate }: { onNavigate?: () => void }) {
  const { demo } = useDemoMode();
  return (
    <>
      {NAV_GROUPS.map((group) => (
        <div key={group.labelKey}>
          <p className="px-3 pt-4 pb-1 font-display text-[10px] font-semibold tracking-[0.1em] text-ink-3 uppercase">
            {t(group.labelKey)}
          </p>
          <div>
            {group.items
              .filter((item) => !demo || !NOT_IN_DEMO.has(item.to))
              .map((item) => (
                <NavItemLink key={item.to} item={item} onNavigate={onNavigate} />
              ))}
          </div>
        </div>
      ))}
      <LanguageSwitch className="px-1 pt-5" />
    </>
  );
}

function NavItemLink({ item, onNavigate }: { item: NavItemDef; onNavigate?: () => void }) {
  const Icon = item.icon;
  return (
    <NavLink
      to={item.to}
      onClick={onNavigate}
      className={({ isActive }) =>
        cn(
          'focus-ring relative flex items-center gap-2 rounded-r-sm py-1.5 pr-2.5 pl-3 text-[13px] transition-colors',
          isActive
            ? 'bg-brand-bg font-medium text-ink'
            : 'text-ink-2 hover:bg-accent hover:text-ink',
        )
      }
    >
      {({ isActive }) => (
        <>
          {isActive && (
            <span aria-hidden className="absolute inset-y-0 left-0 w-0.5 rounded-r-full bg-brand" />
          )}
          <Icon size={16} aria-hidden className="shrink-0" />
          <span className="truncate">{t(item.labelKey)}</span>
        </>
      )}
    </NavLink>
  );
}

/**
 * SidebarNav — the persistent left app sidebar (lg+). Swiss Ledger: white
 * surface on the grey canvas, hairline separation, tiny uppercase group
 * eyebrows. Below lg the MobileNav drawer takes over (see TopBar).
 */
export function SidebarNav() {
  return (
    <aside className="sticky top-0 hidden h-screen w-56 shrink-0 flex-col border-r border-rule bg-surface lg:flex">
      <div className="px-4 pt-4 pb-2">
        <div className="flex items-center gap-2">
          <span aria-hidden className="size-2 rounded-[2px] bg-brand" />
          <span className="font-display text-sm font-semibold tracking-[0.2em] text-ink uppercase">
            {t('app.name')}
          </span>
        </div>
        <p className="mt-1 text-[11px] text-ink-3">{t('app.subtitle')}</p>
      </div>
      <nav aria-label={t('nav.aria.main')} className="min-h-0 flex-1 overflow-y-auto px-2 pb-4">
        <NavGroups />
      </nav>
    </aside>
  );
}
