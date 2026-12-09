import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import type { ComponentProps } from "react";

const button = cva("button", { variants:{variant:{default:"button-primary", outline:"button-outline", ghost:"button-ghost"}}, defaultVariants:{variant:"default"} });

export function Button({ className, variant, asChild, ...props }: ComponentProps<"button"> & VariantProps<typeof button> & {asChild?:boolean}) {
  const Component = asChild ? Slot : "button";
  return <Component className={button({variant, className})} {...props} />;
}
