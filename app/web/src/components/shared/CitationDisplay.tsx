import { FileSearch } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { citationLocator, type Citation } from '@/types/contracts';

interface CitationDisplayProps {
  citation: Citation | null | undefined;
  /** When set, the locator becomes a button that opens the Beleg panel. */
  onSelect?: (citation: Citation) => void;
  compact?: boolean;
}

export function CitationDisplay({ citation, onSelect, compact = false }: CitationDisplayProps) {
  if (!citation) {
    return (
      <Badge variant="warning" className="bg-warn-bg">
        Nicht belegt
      </Badge>
    );
  }
  const locator = citationLocator(citation);
  const inner = (
    <span className="inline-flex max-w-56 items-center gap-1.5 overflow-hidden text-[11px] text-ink">
      <FileSearch className="size-3.5 shrink-0" aria-hidden />
      <span className="truncate font-medium">{locator}</span>
    </span>
  );
  const body = onSelect ? (
    <Button
      variant="ghost"
      size="sm"
      className="h-6 max-w-56 px-1.5"
      onClick={() => onSelect(citation)}
      title={citation.snippet ?? locator}
    >
      {inner}
    </Button>
  ) : (
    inner
  );
  if (compact) return body;
  return (
    <Tooltip>
      <TooltipTrigger asChild>{body}</TooltipTrigger>
      <TooltipContent>
        <p className="font-mono text-[11px]">{locator}</p>
        {citation.snippet && (
          <p className="mt-1 max-w-64 text-[11px] text-primary-foreground">{citation.snippet}</p>
        )}
      </TooltipContent>
    </Tooltip>
  );
}
