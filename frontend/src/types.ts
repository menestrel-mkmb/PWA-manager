export interface Persona {
  id: number;
  name: string;
  enabled: boolean;
  app_ids: string[];
}

export interface AppItem {
  id: string;
  name: string;
  url: string;
}

export interface AppItemExtended extends AppItem {
  isUnique?: boolean;
  appearsInCount?: number;
}

export interface LogEntry {
  time: string;
  message: string;
}