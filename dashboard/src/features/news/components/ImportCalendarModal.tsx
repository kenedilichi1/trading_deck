import {
  Button,
  Group,
  Modal,
  NativeSelect,
  SegmentedControl,
  Stack,
  Text,
  Textarea,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconCheck, IconUpload } from "@tabler/icons-react";
import { useRef, useState } from "react";
import { api } from "@/api/client";
import { ErrorNote } from "@/components/States";
import { MAX_CALENDAR_UPLOAD_BYTES } from "@/features/news/utils/newsOptions";

/** Paste or choose a CSV/JSON release schedule and import it. Mounted only while open. */
export function ImportCalendarModal({
  onClose,
  onImported,
}: {
  onClose: () => void;
  onImported: (saved: number) => void;
}) {
  const [importFormat, setImportFormat] = useState<"csv" | "json">("csv");
  const [importContent, setImportContent] = useState("");
  const [importSource, setImportSource] = useState("calendar_upload");
  const [importBusy, setImportBusy] = useState(false);
  const [importError, setImportError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const handleFileUpload = async (file: File | null) => {
    if (!file) return;
    if (file.size > MAX_CALENDAR_UPLOAD_BYTES) {
      setImportError(
        "File is too large. Calendar uploads must be 5 MB or smaller.",
      );
      return;
    }
    const text = await file.text();
    setImportContent(text);
    if (file.name.toLowerCase().endsWith(".json")) {
      setImportFormat("json");
    } else if (file.name.toLowerCase().endsWith(".csv")) {
      setImportFormat("csv");
    }
    setImportError(null);
  };

  const handleImportSubmit = async () => {
    if (importContent.trim() === "") {
      setImportError(
        "Paste CSV/JSON content or choose a file before importing.",
      );
      return;
    }
    setImportBusy(true);
    setImportError(null);
    try {
      const res = await api.importCalendar({
        format: importFormat,
        content: importContent,
        source: importSource.trim() || "calendar_upload",
      });
      onImported(res.saved);
      notifications.show({
        color: "teal",
        icon: <IconCheck size={16} />,
        title: "Calendar imported",
        message: `Imported ${res.saved} calendar ${res.saved === 1 ? "event" : "events"}.`,
      });
    } catch (e) {
      setImportError(e instanceof Error ? e.message : String(e));
    } finally {
      setImportBusy(false);
    }
  };

  return (
    <Modal
      opened
      onClose={() => {
        onClose();
      }}
      title="Import economic calendar"
      size="lg"
    >
      <Stack gap="md">
        <Text size="sm" c="dimmed">
          Upload a CSV or JSON release schedule, or paste the contents below.
        </Text>

        <Group justify="space-between" wrap="wrap" gap="sm">
          <SegmentedControl
            value={importFormat}
            onChange={(val) => {
              setImportFormat(val === "json" ? "json" : "csv");
            }}
            data={[
              { label: "CSV", value: "csv" },
              { label: "JSON", value: "json" },
            ]}
          />
          <input
            ref={fileInputRef}
            type="file"
            accept=".csv,.json,text/csv,application/json"
            style={{ display: "none" }}
            onChange={(e) => {
              void handleFileUpload(e.target.files?.[0] ?? null);
              e.currentTarget.value = "";
            }}
          />
          <Button
            variant="light"
            size="xs"
            leftSection={<IconUpload size={14} />}
            onClick={() => {
              fileInputRef.current?.click();
            }}
          >
            Choose CSV / JSON file
          </Button>
        </Group>

        <Textarea
          label="Calendar data"
          placeholder={
            importFormat === "csv"
              ? "currency,title,impact,scheduled_at,actual,forecast,previous,unit\nUSD,US Nonfarm Payrolls,high,2026-05-01T12:30:00Z,,185,170,K"
              : '[{"currency":"USD","title":"US Nonfarm Payrolls","impact":"high","scheduled_at":"2026-05-01T12:30:00Z"}]'
          }
          minRows={6}
          autosize
          value={importContent}
          onChange={(e) => {
            setImportContent(e.currentTarget.value);
            setImportError(null);
          }}
        />

        <NativeSelect
          label="Source label"
          value={importSource}
          data={[
            { value: "calendar_upload", label: "Manual upload" },
            {
              value: "official_schedule",
              label: "Official central-bank / stats schedule",
            },
          ]}
          onChange={(e) => {
            setImportSource(e.currentTarget.value);
          }}
        />

        {importError && (
          <ErrorNote
            message={importError}
            hint="Check the column headers or JSON structure and try again."
          />
        )}

        <Group justify="flex-end" gap="xs">
          <Button
            variant="subtle"
            onClick={() => {
              onClose();
            }}
          >
            Cancel
          </Button>
          <Button
            loading={importBusy}
            onClick={() => {
              void handleImportSubmit();
            }}
          >
            Import events
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
