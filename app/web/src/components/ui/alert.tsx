import * as React from 'react';
import { cn } from '@/lib/utils';

type Variant = 'default' | 'destructive' | 'warning' | 'success';

const variants: Record<Variant, string> = {
  default: 'bg-background text-foreground [&>svg]:text-foreground',
  destructive:
    'border-destructive/50 text-destructive dark:border-destructive [&>svg]:text-destructive',
  warning: 'border-warning/50 text-warning-foreground [&>svg]:text-warning-foreground',
  success: 'border-success/50 text-success-foreground [&>svg]:text-success-foreground',
};

function Alert({
  className,
  variant = 'default',
  ...props
}: React.HTMLAttributes<HTMLDivElement> & { variant?: Variant }) {
  return (
    <div
      data-slot="alert"
      role="alert"
      className={cn(
        'relative grid w-full grid-cols-[auto_1fr] items-start gap-x-3 rounded-lg border px-4 py-3 text-sm has-[>svg]:grid-cols-[auto_1fr]',
        variants[variant],
        className,
      )}
      {...props}
    />
  );
}

function AlertTitle({ className, ...props }: React.HTMLAttributes<HTMLHeadingElement>) {
  return (
    <h2 data-slot="alert-title" className={cn('col-start-2 font-medium', className)} {...props} />
  );
}

function AlertDescription({ className, ...props }: React.HTMLAttributes<HTMLParagraphElement>) {
  return (
    <p data-slot="alert-description" className={cn('col-start-2 text-sm', className)} {...props} />
  );
}

export { Alert, AlertTitle, AlertDescription };
