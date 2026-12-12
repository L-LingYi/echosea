import { motion } from "framer-motion";

interface AliveAuraProps {
  energy: number;
  mood: number;
  isAwake: boolean;
}

interface AuraPalette {
  label: string;
  primary: string;
  secondary: string;
}

export function resolveAura(
  energy: number,
  mood: number,
  isAwake: boolean
): AuraPalette {
  if (!isAwake || energy < 35) {
    return {
      label: "困倦深靛",
      primary: "rgba(99, 102, 241, 0.24)",
      secondary: "rgba(79, 70, 229, 0.14)",
    };
  }
  if (mood <= -0.25) {
    return {
      label: "烦躁珊瑚",
      primary: "rgba(251, 113, 133, 0.24)",
      secondary: "rgba(244, 63, 94, 0.13)",
    };
  }
  if (mood >= 0.28) {
    return {
      label: "暖杏愉悦",
      primary: "rgba(251, 146, 60, 0.24)",
      secondary: "rgba(253, 186, 116, 0.14)",
    };
  }
  return {
    label: "晴空平静",
    primary: "rgba(56, 189, 248, 0.22)",
    secondary: "rgba(14, 165, 233, 0.12)",
  };
}

export function AliveAura({ energy, mood, isAwake }: AliveAuraProps) {
  const palette = resolveAura(energy, mood, isAwake);

  return (
    <div
      aria-hidden="true"
      className="pointer-events-none fixed inset-x-0 top-0 z-0 h-[340px] overflow-hidden"
    >
      <motion.div
        animate={{
          background: `radial-gradient(65% 75% at 24% 12%, ${palette.primary} 0%, transparent 72%), radial-gradient(60% 70% at 82% 8%, ${palette.secondary} 0%, transparent 70%)`,
        }}
        transition={{ duration: 1.2, ease: "easeInOut" }}
        className="h-full w-full blur-2xl"
      />
    </div>
  );
}
