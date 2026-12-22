import { settingNumber } from "./format";
import { errorText, useResetSetting, useSaveSetting, useSettings } from "./queries";
import { useConsole } from "./store";
import type { SettingView } from "./types";

function Setting({ setting }: { setting: SettingView }) {
  const typed = useConsole((state) => state.settingEdits[setting.name]);
  const edit = useConsole((state) => state.editSetting);
  const save = useSaveSetting();
  const reset = useResetSetting();
  const busy = save.isPending || reset.isPending;
  const error = save.error ?? reset.error;
  const shown = typed ?? settingNumber(setting.value);
  const value = Number(shown);
  const changed = typed !== undefined && shown.trim() !== "" && Number.isFinite(value) && value !== setting.value;
  const id = `setting-${setting.name}`;

  const onSave = () => {
    reset.reset();
    save.mutate({ name: setting.name, value }, { onSuccess: () => edit(setting.name, null) });
  };
  const onReset = () => {
    save.reset();
    reset.mutate({ name: setting.name }, { onSuccess: () => edit(setting.name, null) });
  };

  return (
    <li className="setting">
      <div className="setting-head">
        <label htmlFor={id}>{setting.label}</label>
        {setting.overridden && <span className="pill overridden">Overridden</span>}
      </div>
      <p className="muted small" id={`${id}-about`}>
        {setting.description} Default {settingNumber(setting.default)}; from {settingNumber(setting.minimum)} to{" "}
        {settingNumber(setting.maximum)}
        {setting.kind === "int" ? ", whole numbers" : ""}.
      </p>
      <div className="setting-controls">
        <input
          id={id}
          type="number"
          inputMode={setting.kind === "int" ? "numeric" : "decimal"}
          min={setting.minimum}
          max={setting.maximum}
          step={setting.kind === "int" ? 1 : "any"}
          value={shown}
          aria-describedby={`${id}-about`}
          onChange={(event) => edit(setting.name, event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && changed && !busy) onSave();
          }}
        />
        <button type="button" className="primary" disabled={!changed || busy} onClick={onSave}>
          Save
        </button>
        <button type="button" className="ghost" disabled={!setting.overridden || busy} onClick={onReset}>
          Reset to default
        </button>
        {typed !== undefined && (
          <button type="button" className="ghost" disabled={busy} onClick={() => edit(setting.name, null)}>
            Discard
          </button>
        )}
      </div>
      {error && (
        <p className="error" role="alert">
          {errorText(error)}
        </p>
      )}
    </li>
  );
}

export function Settings() {
  const settings = useSettings();
  let body;
  if (settings.isPending) body = <p className="muted">Loading…</p>;
  else if (settings.isError) {
    body = (
      <p className="error" role="alert">
        Could not load the settings: {errorText(settings.error)}
      </p>
    );
  } else {
    const groups = new Map<string, SettingView[]>();
    for (const setting of settings.data) groups.set(setting.group, [...(groups.get(setting.group) ?? []), setting]);
    body = [...groups.entries()].map(([group, members]) => {
      const groupId = `group-${group.toLowerCase().replaceAll(/[^a-z0-9]+/g, "-")}`;
      return (
        <section key={group} className="setting-group" aria-labelledby={groupId}>
          <h3 id={groupId}>{group}</h3>
          <ul className="settings-list">
            {members.map((setting) => (
              <Setting key={setting.name} setting={setting} />
            ))}
          </ul>
        </section>
      );
    });
  }
  return (
    <section className="panel console-section" aria-labelledby="settings-title">
      <h2 id="settings-title">Settings</h2>
      <p className="note">
        A saved value applies at once, to the running world and to every world after it, and is recorded in the change
        log with the value before. Reset to default goes back to the environment's value or the code's default.
      </p>
      {body}
    </section>
  );
}
