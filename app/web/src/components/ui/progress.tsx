import * as React from 'react';
import { cn } from '@/lib/utils';

export interface ProgressProps extends React.HTMLAttributes<HTMLDivElement> {
  value?: number; // 0..100
  tone?: 'default' | 'warning' | 'destructive';
}

const tones = {
  default: 'bg-primary',
  warning: 'bg-warning',
  destructive: 'bg-destructive',
};

function Progress({ className, value = 0, tone = 'default', ...props }: ProgressProps) {
  const clamped = Math.min(100, Math.max(0, value));
  return (
    <div
      data-slot="progress"
      className={cn('relative h-1.5 w-full overflow-hidden rounded-sm bg-secondary', className)}
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={clamped}
      {...props}
    >
      <div
        className={cn('h-full w-full flex-1 rounded-sm transition-all', tones[tone])}
        style={{ transform: `translateX(-${100 - clamped}%)` }}
      />
    </div>
  );
}

export { Progress };
