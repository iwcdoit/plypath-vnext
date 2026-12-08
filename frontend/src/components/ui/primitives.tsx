// Radix primitives composed as local shadcn/ui components.
import { forwardRef, useRef, type ComponentPropsWithoutRef, type ReactNode } from "react";
import { Dialog as D, Popover as P, Select as S, Slot, Tooltip as T } from "radix-ui";
import { cva, type VariantProps } from "class-variance-authority";
import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";
import { Check, ChevronDown, ChevronUp, X, CircleCheck, CircleDashed, CircleAlert, LoaderCircle, Pause } from "lucide-react";
import { activeStates, awaitingStates, label } from "../../lib/display";

export const cn = (...input: ClassValue[]) => twMerge(clsx(input));
const variants = cva("control inline-flex items-center justify-center gap-2", {
  variants: { variant: { default:"control-base", primary:"control-primary", ghost:"control-ghost", icon:"control-icon", chip:"control-chip", danger:"control-danger" } },
  defaultVariants: { variant:"default" },
});
export const Button = forwardRef<HTMLButtonElement, ComponentPropsWithoutRef<"button"> & VariantProps<typeof variants> & {asChild?:boolean}>(
  ({variant, className, type = "button", asChild, ...props}, ref) => {
    const Component = asChild ? Slot.Root : "button";
    return <Component ref={ref} type={type} className={cn(variants({ variant }), className)} {...props}/>;
  },
);
Button.displayName = "Button";

export function Tooltip({text, children}: {text:string; children:ReactNode}) {
  return <T.Root><T.Trigger asChild>{children}</T.Trigger><T.Portal>
    <T.Content className="tooltip" sideOffset={5}>{text}</T.Content>
  </T.Portal></T.Root>;
}
export const TooltipProvider = T.Provider;

export type ChoiceItem = { value:string; label:string; disabled?:boolean };
export function Select({value, onChange, items, label: title, placeholder, disabled, id}: {
  value:string; onChange:(value:string)=>void; items:ChoiceItem[]; label:string; placeholder?:string; disabled?:boolean; id?:string;
}) {
  return <S.Root value={value} onValueChange={onChange} disabled={disabled}>
    <S.Trigger id={id} className="select-trigger control" aria-label={title}><S.Value placeholder={placeholder}/><S.Icon asChild><ChevronDown size={14}/></S.Icon></S.Trigger>
    <S.Portal><S.Content position="popper" align="start" sideOffset={5} collisionPadding={10} className="select-content">
      <S.ScrollUpButton className="select-scroll"><ChevronUp size={14}/></S.ScrollUpButton>
      <S.Viewport className="select-viewport" nonce={document.querySelector<HTMLMetaElement>('meta[name="plypath-style-nonce"]')?.content}>{items.map(item => <S.Item className="select-option" key={item.value} value={item.value} disabled={item.disabled}>
        <S.ItemText>{item.label}</S.ItemText><S.ItemIndicator className="select-check"><Check size={14}/></S.ItemIndicator>
      </S.Item>)}</S.Viewport>
      <S.ScrollDownButton className="select-scroll"><ChevronDown size={14}/></S.ScrollDownButton>
    </S.Content></S.Portal>
  </S.Root>;
}

export function Dialog({title, description, onClose, children, className, footer}: {
  title:string; description?:string; onClose:()=>void; children:ReactNode; className?:string; footer?:ReactNode;
}) {
  const focusBeforeOpen = useRef(document.activeElement);
  return <D.Root open onOpenChange={open => { if (!open) onClose(); }}>
    <D.Portal><D.Overlay className="dialog-overlay"/><D.Content className={cn("dialog-panel", className)} {...(!description && {"aria-describedby":undefined})}
      onCloseAutoFocus={event=>{
        const element=focusBeforeOpen.current;
        if(element instanceof HTMLElement&&element.isConnected){event.preventDefault();element.focus({preventScroll:true});}
      }}>
      <header className="dialog-header">
        <div><D.Title>{title}</D.Title>{description && <D.Description>{description}</D.Description>}</div>
        <D.Close asChild><Button variant="icon" aria-label="关闭"><X size={16}/></Button></D.Close>
      </header>
      <div className="dialog-body">{children}</div>{footer && <footer className="dialog-footer">{footer}</footer>}
    </D.Content></D.Portal>
  </D.Root>;
}

export function Popover({open, setOpen, trigger, children, label:title, className, onCloseAutoFocus}: {
  open:boolean; setOpen:(open:boolean)=>void; trigger:ReactNode; children:ReactNode; label:string; className?:string;
  onCloseAutoFocus?:(event:Event)=>void;
}) {
  return <P.Root open={open} onOpenChange={setOpen}><P.Trigger asChild>{trigger}</P.Trigger>
    <P.Portal><P.Content aria-label={title} className={cn("popover-panel", className)} side="top" align="start" sideOffset={9} collisionPadding={12}
      onCloseAutoFocus={onCloseAutoFocus}>
      <header className="popover-header"><strong>{title}</strong><P.Close asChild><Button variant="icon" aria-label="关闭"><X size={15}/></Button></P.Close></header>
      <div className="popover-body">{children}</div>
    </P.Content></P.Portal>
  </P.Root>;
}

export function Status({value, compact = false, text}: {value:string; compact?:boolean; text?:string}) {
  const running = ["running", "starting", "executing", "continuing"].includes(value);
  const good = ["delivered","completed","succeeded","passed","executed","integrated","adopted"].includes(value);
  const failed = ["interrupted","failed"].includes(value);
  const waiting = awaitingStates.has(value);
  const tone = running ? "live" : good ? "good" : failed ? "bad" : waiting ? "wait" : "neutral";
  const Icon = running ? LoaderCircle : good ? CircleCheck : failed || waiting ? CircleAlert : value === "cancelled" ? Pause : CircleDashed;
  return <span className="status inline-flex items-center gap-1.5" data-tone={tone} aria-label={compact ? label(value) : undefined}>
    <Icon className={running && activeStates.has(value) ? "spinner" : undefined} size={14} aria-hidden="true"/>
    {!compact && <span>{text || label(value)}</span>}
  </span>;
}

export function Field({label: title, children, hint}: {label:string; children:ReactNode; hint?:string}) {
  return <div className="field"><div className="field-label">{title}</div>{children}{hint && <small className="muted">{hint}</small>}</div>;
}
