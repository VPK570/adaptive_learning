import React from 'react';
import { Award, Compass, Flag, Flame, GraduationCap, Layers, ListChecks, MessageCircle, Star, Trophy, Zap } from 'lucide-react';

const ICONS = {
  flag: Flag,
  'list-checks': ListChecks,
  star: Star,
  flame: Flame,
  zap: Zap,
  layers: Layers,
  'graduation-cap': GraduationCap,
  compass: Compass,
  'message-circle': MessageCircle,
  trophy: Trophy,
};

export default function BadgeIcon({ icon, size = 20 }: { icon: string; size?: number }) {
  const Icon = ICONS[icon as keyof typeof ICONS] ?? Award;
  return <Icon size={size} aria-hidden="true" />;
}
