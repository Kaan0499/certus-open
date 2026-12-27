import { useState } from 'react';
import { ArrowRight, Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { useDemoStart } from '@/hooks/useDemoStart';
import { lt } from '@/lib/i18n';

/** One click into the example tender, shown on the entry screens in demo mode. */
export function DemoStartButton() {
  const { startDemo } = useDemoStart();
  const [working, setWorking] = useState(false);
  const [failed, setFailed] = useState(false);

  const start = async () => {
    setWorking(true);
    setFailed(false);
    try {
      await startDemo();
    } catch {
      setFailed(true);
      setWorking(false);
    }
  };

  return (
    <div className="mb-6 grid w-full max-w-md gap-2 text-center">
      <Button
        size="lg"
        className="w-full"
        disabled={working}
        onClick={() => void start()}
        data-testid="demo-start"
      >
        {working ? (
          <Loader2 className="size-4 animate-spin" aria-hidden />
        ) : (
          <ArrowRight className="size-4" aria-hidden />
        )}
        {lt('Beispiel ansehen', 'Open the example')}
      </Button>
      <p className="text-xs text-ink-2">
        {lt(
          'Ohne Anmeldung. Alle Firmen und Preise sind erfunden.',
          'No sign-up. All companies and prices are made up.',
        )}
      </p>
      {failed && (
        <p role="alert" className="text-xs text-ko">
          {lt(
            'Das Beispiel konnte nicht geöffnet werden. Läuft der Server?',
            'The example could not be opened. Is the server running?',
          )}
        </p>
      )}
    </div>
  );
}
