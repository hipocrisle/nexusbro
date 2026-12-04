import Vybor from "./Vybor";
import timezoneIds from "./timezoneIds.json";

// Keep the IANA identifier in every label: search works for both a city and its ID.
const names: Record<string, string> = {
  UTC: "Всемирное время",
  "Etc/UTC": "Всемирное время",
  "Asia/Almaty": "Алматы",
  "Asia/Aqtau": "Актау",
  "Asia/Aqtobe": "Актобе",
  "Asia/Atyrau": "Атырау",
  "Asia/Qostanay": "Костанай",
  "Asia/Qyzylorda": "Кызылорда",
  "Asia/Oral": "Уральск",
  "Europe/Moscow": "Москва",
  "Europe/Kaliningrad": "Калининград",
  "Europe/Samara": "Самара",
  "Europe/Volgograd": "Волгоград",
  "Asia/Yekaterinburg": "Екатеринбург",
  "Asia/Omsk": "Омск",
  "Asia/Novosibirsk": "Новосибирск",
  "Asia/Krasnoyarsk": "Красноярск",
  "Asia/Irkutsk": "Иркутск",
  "Asia/Yakutsk": "Якутск",
  "Asia/Vladivostok": "Владивосток",
  "Asia/Magadan": "Магадан",
  "Asia/Kamchatka": "Камчатка",
  "Europe/Minsk": "Минск",
  "Europe/Kyiv": "Киев",
  "Asia/Tbilisi": "Тбилиси",
  "Asia/Yerevan": "Ереван",
  "Asia/Baku": "Баку",
  "Asia/Tashkent": "Ташкент",
  "Asia/Bishkek": "Бишкек",
  "Asia/Dubai": "Дубай",
  "Asia/Bangkok": "Бангкок",
  "Asia/Shanghai": "Шанхай",
  "Asia/Tokyo": "Токио",
  "Asia/Singapore": "Сингапур",
  "Europe/Berlin": "Берлин",
  "Europe/Paris": "Париж",
  "Europe/London": "Лондон",
  "Europe/Prague": "Прага",
  "Europe/Istanbul": "Стамбул",
  "America/New_York": "Нью-Йорк",
  "America/Los_Angeles": "Лос-Анджелес",
};
const ids = [...new Set(timezoneIds.ids)];
const preferred = ["Asia/Almaty", "Europe/Moscow", "UTC"];
const ordered = [...preferred.filter(id => ids.includes(id)), ...ids.filter(id => !preferred.includes(id))];
export const timezoneOptions = ordered.map(id => ({ id, label: names[id] ? `${names[id]} · ${id}` : id.replace(/_/g, " ") + (id.includes("_") ? ` · ${id}` : "") }));

export default function TimezonePicker({ value, onChange, disabled = false, restarting = false, privateProfile = false }: {
  value: string; onChange: (timezone: string) => void; disabled?: boolean; restarting?: boolean; privateProfile?: boolean;
}) {
  return <label className="timezone-picker">Часовой пояс
    <Vybor aria-label="Часовой пояс" value={value} disabled={disabled} onChange={event => onChange(event.target.value)}>
      <option value="">Как в системе</option>
      {value && !ids.includes(value) && <option value={value} disabled>Недоступный часовой пояс · {value}</option>}
      {timezoneOptions.map(option => <option value={option.id} key={option.id}>{option.label}</option>)}
    </Vybor>
    <small>{restarting ? (privateProfile ? "Приватный сеанс этой супер-вкладки начнётся заново; входы на сайты сбросятся." : "Перезапустится только эта супер-вкладка; её страницы перезагрузятся.") : "Для всех вкладок этой супер-вкладки."}</small>
  </label>;
}
