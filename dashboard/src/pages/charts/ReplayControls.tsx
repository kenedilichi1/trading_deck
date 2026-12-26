import { Badge, Button, Card, Group, SegmentedControl, Slider } from "@mantine/core";
import { IconPlayerPause, IconPlayerPlay, IconPlayerSkipForward, IconRotateClockwise } from "@tabler/icons-react";
import { SPEED_OPTIONS, formatBarTime } from "./helpers";

/** Play, step, reset and scrub through stored bars one at a time. */
export function ReplayControls({
  playing,
  speed,
  onSpeed,
  cursor,
  effectiveCount,
  totalBars,
  cutoffTime,
  onTogglePlay,
  onStep,
  onReset,
  onShowAll,
  onSeek,
}: {
  playing: boolean;
  speed: string;
  onSpeed: (v: string) => void;
  cursor: number | null;
  effectiveCount: number;
  totalBars: number;
  cutoffTime: string | null;
  onTogglePlay: () => void;
  onStep: () => void;
  onReset: () => void;
  onShowAll: () => void;
  onSeek: (v: number) => void;
}) {
  return (
              <Card withBorder radius="md" p="sm">
                <Group gap="sm" align="center" wrap="wrap">
                  <Button
                    size="xs"
                    variant={playing ? "filled" : "light"}
                    leftSection={
                      playing ? (
                        <IconPlayerPause size={14} />
                      ) : (
                        <IconPlayerPlay size={14} />
                      )
                    }
                    onClick={onTogglePlay}
                    aria-label={playing ? "Pause replay" : "Play replay"}
                  >
                    {playing ? "Pause" : "Play replay"}
                  </Button>
                  <Button
                    size="xs"
                    variant="default"
                    leftSection={<IconPlayerSkipForward size={14} />}
                    onClick={onStep}
                    disabled={effectiveCount >= totalBars && cursor !== null}
                    aria-label="Step forward"
                  >
                    Step +1
                  </Button>
                  <Button
                    size="xs"
                    variant="default"
                    leftSection={<IconRotateClockwise size={14} />}
                    onClick={onReset}
                    aria-label="Reset replay"
                  >
                    Reset
                  </Button>
                  {cursor !== null && (
                    <Button size="xs" variant="subtle" onClick={onShowAll}>
                      Show all
                    </Button>
                  )}
                  <SegmentedControl
                    size="xs"
                    data={SPEED_OPTIONS}
                    value={speed}
                    onChange={onSpeed}
                    aria-label="Replay speed"
                  />
                  <Slider
                    value={effectiveCount}
                    min={1}
                    max={totalBars}
                    onChange={onSeek}
                    style={{ flex: 1, minWidth: 140 }}
                    aria-label="Replay position"
                  />
                  <Badge
                    variant="light"
                    color={playing ? "teal" : "gray"}
                    size="sm"
                  >
                    Bar {effectiveCount} / {totalBars}
                    {cutoffTime ? ` · ${formatBarTime(cutoffTime)}` : ""}
                  </Badge>
                </Group>
              </Card>
  );
}
