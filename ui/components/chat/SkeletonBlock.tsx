"use client";

import { motion } from "framer-motion";
import { cn } from "@/lib/utils";

interface SkeletonBlockProps {
  className?: string;
}

export function SkeletonBlock({ className }: SkeletonBlockProps) {
  return (
    <motion.div
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      className={cn(
        "rounded-lg bg-zinc-100 dark:bg-zinc-800/60 animate-pulse",
        className,
      )}
      aria-hidden="true"
    />
  );
}
