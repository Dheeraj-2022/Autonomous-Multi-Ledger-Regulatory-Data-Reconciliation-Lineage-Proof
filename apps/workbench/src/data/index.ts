import { FixtureDataSource, type WorkbenchDataSource } from "./source";

/** The workbench's one data source. L00: static fixture snapshots, no API. */
export const data: WorkbenchDataSource = new FixtureDataSource(import.meta.env.BASE_URL);
