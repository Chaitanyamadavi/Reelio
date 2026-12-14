import type { ComponentProps } from "react"
import { cva, type VariantProps } from "class-variance-authority"
import { Slot } from "@radix-ui/react-slot"
import { cn } from "@/lib/utils"

const buttonVariants = cva(
  "inline-flex max-w-full items-center justify-center gap-2 rounded-md text-sm font-semibold text-center leading-tight transition-colors border focus-visible:ring-[3px] focus-visible:ring-ring/40 disabled:cursor-not-allowed disabled:shadow-none disabled:bg-[#eceef4] disabled:border-[#d3d7e2] disabled:text-[#646878] [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        default: "bg-primary border-primary shadow-sm text-primary-foreground enabled:hover:bg-[#3925bc] enabled:hover:border-[#3925bc]",
        ghost: "bg-card border-[#c4c9da] enabled:hover:bg-secondary enabled:hover:border-primary",
        outline: "bg-card text-[#403594] border-[#a19acd] hover:bg-secondary hover:border-primary",
        secondary: "bg-secondary border-[#b9b3e8] text-secondary-foreground hover:bg-[#dfdbff] hover:border-primary",
      },
      size: {
        default: "min-h-10 py-2 px-4",
        sm: "min-h-9 py-1.5 px-3",
        lg: "min-h-12 py-2 px-6",
        "icon-sm": "size-9 shrink-0",
      },
    },
    defaultVariants: { variant: "default", size: "default" },
  },
)

export function Button({
  asChild = false,
  className,
  variant,
  size,
  ...props
}: ComponentProps<"button"> & VariantProps<typeof buttonVariants> & { asChild?: boolean }) {
  const Component = asChild ? Slot : "button"

  return (
    <Component
      data-slot="button"
      className={cn(buttonVariants({ variant, size }), className)}
      {...props}
    />
  )
}
