import { ActionIcon, Box, NavLink, ScrollArea, Stack, Text, Tooltip } from "@mantine/core";
import { IconLayoutSidebarLeftCollapse, IconLayoutSidebarLeftExpand } from "@tabler/icons-react";
import { Link, useLocation } from "react-router-dom";
import { isActivePath, NAV_SECTIONS } from "@/config/nav";

/** Sections of pages. `collapsed` shows icons only (desktop); on a phone the whole bar slides in. */
export function Sidebar({
  collapsed,
  onToggleCollapsed,
  onNavigate,
  search,
  footer,
}: {
  collapsed: boolean;
  onToggleCollapsed: () => void;
  onNavigate: () => void;
  search: string;
  footer: string;
}) {
  const { pathname } = useLocation();
  return (
    <>
      <ScrollArea style={{ flex: 1 }} type="auto">
        <Stack gap="md" component="nav" aria-label="Pages" p="xs">
          {NAV_SECTIONS.map((section) => (
            <Box key={section.title} role="group" aria-label={section.title}>
              {!collapsed && (
                <Text size="xs" fw={700} c="dimmed" tt="uppercase" px="sm" pb={4} style={{ letterSpacing: "0.06em" }}>
                  {section.title}
                </Text>
              )}
              <Stack gap={2}>
                {section.items.map((item) => {
                  const active = isActivePath(item, pathname);
                  const link = (
                    <NavLink
                      key={item.to}
                      component={Link}
                      to={{ pathname: item.to, search: item.keepRun ? search : "" }}
                      label={collapsed ? undefined : item.label}
                      aria-label={collapsed ? item.label : undefined}
                      aria-current={active ? "page" : undefined}
                      leftSection={<item.icon size={19} stroke={1.7} />}
                      active={active}
                      variant="light"
                      onClick={onNavigate}
                      styles={collapsed ? { root: { justifyContent: "center" }, section: { margin: 0 } } : undefined}
                    />
                  );
                  return collapsed ? (
                    <Tooltip key={item.to} label={item.label} position="right">
                      {link}
                    </Tooltip>
                  ) : (
                    link
                  );
                })}
              </Stack>
            </Box>
          ))}
        </Stack>
      </ScrollArea>
      <Box p="sm" style={{ borderTop: "1px solid var(--mantine-color-default-border)" }}>
        {!collapsed && (
          <Text size="xs" c="dimmed" mb="xs">
            {footer}
          </Text>
        )}
        <Tooltip label={collapsed ? "Expand menu" : "Collapse menu"} position="right">
          <ActionIcon
            variant="subtle"
            color="gray"
            visibleFrom="sm"
            aria-label={collapsed ? "Expand menu" : "Collapse menu"}
            onClick={onToggleCollapsed}
          >
            {collapsed ? <IconLayoutSidebarLeftExpand size={18} /> : <IconLayoutSidebarLeftCollapse size={18} />}
          </ActionIcon>
        </Tooltip>
      </Box>
    </>
  );
}
