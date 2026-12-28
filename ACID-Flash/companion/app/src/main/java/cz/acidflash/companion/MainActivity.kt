package cz.acidflash.companion

import android.Manifest
import android.app.Activity
import android.content.pm.PackageManager
import android.hardware.Sensor
import android.hardware.SensorManager
import android.net.wifi.WifiManager
import android.os.Bundle
import android.provider.CallLog
import android.provider.ContactsContract
import android.provider.Telephony
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.net.Inet4Address
import java.net.NetworkInterface
import java.net.ServerSocket
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import kotlin.concurrent.thread

/**
 * ACID FLASH Companion: HW testy + zálohování bez rootu.
 *
 * Exportuje kontakty, SMS, hovory a seznam aplikací do
 * Android/data/cz.acidflash.companion/files (PC si je stáhne přes USB
 * příkazem adb pull, záložka Zálohování telefonu to umí jedním
 * kliknutím), nebo je nabídne ke stažení přes Wi-Fi (HTTP server
 * v místní síti). Soukromá data jiných aplikací companion bez rootu
 * číst nemůže – sandbox Androidu to nedovolí.
 */
class MainActivity : Activity() {
    private lateinit var output: TextView

    private val permissions = arrayOf(
        Manifest.permission.READ_CONTACTS,
        Manifest.permission.READ_SMS,
        Manifest.permission.READ_CALL_LOG,
    )

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        requestPermissions(permissions, 1)
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 48, 48, 48)
        }
        output = TextView(this)
        layout.addView(Button(this).apply {
            text = "Exportovat zálohu (kontakty, SMS, hovory, aplikace)"
            setOnClickListener { exportBackup() }
        })
        layout.addView(Button(this).apply {
            text = "Stáhnout zálohu přes Wi-Fi (spustit server)"
            setOnClickListener { startWifiServer() }
        })
        layout.addView(Button(this).apply {
            text = "HW testy a senzory"
            setOnClickListener { showSensors() }
        })
        layout.addView(output)
        setContentView(ScrollView(this).apply { addView(layout) })
        output.text = "ACID FLASH Companion\n\n" +
            "Záloha bez rootu: kontakty, SMS, hovory a seznam aplikací " +
            "se uloží do Android/data/cz.acidflash.companion/files. " +
            "V PC je stáhneš v záložce Zálohování telefonu > Bez rootu " +
            "> Stáhnout export z companion aplikace, nebo přes Wi-Fi.\n\n" +
            "Wi-Fi hesla: uložené sítě a hesla Android jiné aplikaci " +
            "neukáže; použij QR sdílení sítě v Nastavení (Android 10+) " +
            "nebo Google zálohu/Seedvault."
    }

    private fun exportDir(): File =
        File(getExternalFilesDir(null), "zaloha").apply { mkdirs() }

    private fun has(permission: String): Boolean =
        checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED

    private fun exportBackup() {
        val dir = exportDir()
        val notes = mutableListOf<String>()
        if (has(Manifest.permission.READ_CONTACTS)) {
            File(dir, "kontakty.vcf").writeText(exportContacts())
            notes += "kontakty.vcf"
        } else notes += "kontakty: chybí oprávnění"
        if (has(Manifest.permission.READ_SMS)) {
            File(dir, "sms.json").writeText(exportSms())
            notes += "sms.json"
        } else notes += "SMS: chybí oprávnění"
        if (has(Manifest.permission.READ_CALL_LOG)) {
            File(dir, "hovory.json").writeText(exportCalls())
            notes += "hovory.json"
        } else notes += "hovory: chybí oprávnění"
        File(dir, "aplikace.json").writeText(exportApps())
        notes += "aplikace.json"
        val zip = File(getExternalFilesDir(null), "acid-flash-zaloha.zip")
        zipDir(dir, zip)
        output.text = "Záloha uložena: ${zip.absolutePath}\n" +
            notes.joinToString("\n") { "- $it" } +
            "\n\nPC: Zálohování telefonu > Bez rootu > Stáhnout export " +
            "z companion aplikace (USB), nebo tlačítko Wi-Fi výše."
    }

    private fun exportContacts(): String {
        val builder = StringBuilder()
        contentResolver.query(
            ContactsContract.CommonDataKinds.Phone.CONTENT_URI,
            arrayOf(
                ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME,
                ContactsContract.CommonDataKinds.Phone.NUMBER,
            ), null, null, null,
        )?.use { cursor ->
            while (cursor.moveToNext()) {
                builder.append("BEGIN:VCARD\nVERSION:3.0\n")
                builder.append("FN:${cursor.getString(0)}\n")
                builder.append("TEL:${cursor.getString(1)}\nEND:VCARD\n")
            }
        }
        return builder.toString()
    }

    private fun exportSms(): String {
        val array = JSONArray()
        contentResolver.query(
            Telephony.Sms.CONTENT_URI,
            arrayOf(Telephony.Sms.ADDRESS, Telephony.Sms.BODY,
                Telephony.Sms.DATE, Telephony.Sms.TYPE),
            null, null, null,
        )?.use { cursor ->
            while (cursor.moveToNext()) {
                array.put(JSONObject()
                    .put("address", cursor.getString(0))
                    .put("body", cursor.getString(1))
                    .put("date", cursor.getLong(2))
                    .put("type", cursor.getInt(3)))
            }
        }
        return array.toString(1)
    }

    private fun exportCalls(): String {
        val array = JSONArray()
        contentResolver.query(
            CallLog.Calls.CONTENT_URI,
            arrayOf(CallLog.Calls.NUMBER, CallLog.Calls.DATE,
                CallLog.Calls.DURATION, CallLog.Calls.TYPE),
            null, null, null,
        )?.use { cursor ->
            while (cursor.moveToNext()) {
                array.put(JSONObject()
                    .put("number", cursor.getString(0))
                    .put("date", cursor.getLong(1))
                    .put("duration", cursor.getLong(2))
                    .put("type", cursor.getInt(3)))
            }
        }
        return array.toString(1)
    }

    private fun exportApps(): String {
        val array = JSONArray()
        packageManager.getInstalledPackages(0).forEach { info ->
            array.put(JSONObject()
                .put("package", info.packageName)
                .put("version", info.versionName ?: ""))
        }
        return array.toString(1)
    }

    private fun zipDir(dir: File, zip: File) {
        ZipOutputStream(FileOutputStream(zip)).use { out ->
            dir.listFiles()?.forEach { file ->
                out.putNextEntry(ZipEntry(file.name))
                file.inputStream().use { it.copyTo(out) }
                out.closeEntry()
            }
        }
    }

    /** Jednoduchý HTTP server v místní síti: nabídne ZIP zálohy. */
    private fun startWifiServer() {
        val zip = File(getExternalFilesDir(null), "acid-flash-zaloha.zip")
        if (!zip.exists()) exportBackup()
        val ip = localIp() ?: "?"
        output.text = "Wi-Fi server běží. V PC otevři:\n" +
            "http://$ip:8765/acid-flash-zaloha.zip\n" +
            "Jen v důvěryhodné domácí síti, po stažení aplikaci zavři."
        thread {
            ServerSocket(8765).use { server ->
                while (true) {
                    server.accept().use { socket ->
                        socket.getInputStream().bufferedReader().readLine()
                        val out = socket.getOutputStream()
                        out.write(
                            ("HTTP/1.1 200 OK\r\nContent-Type: " +
                                "application/zip\r\nContent-Length: " +
                                "${zip.length()}\r\n\r\n").toByteArray())
                        zip.inputStream().use { it.copyTo(out) }
                    }
                }
            }
        }
    }

    private fun localIp(): String? {
        val wifi = getSystemService(WIFI_SERVICE) as? WifiManager
        @Suppress("DEPRECATION")
        val address = wifi?.connectionInfo?.ipAddress ?: 0
        if (address != 0) {
            return listOf(0, 8, 16, 24)
                .joinToString(".") { ((address shr it) and 0xff).toString() }
        }
        return NetworkInterface.getNetworkInterfaces().toList()
            .flatMap { it.inetAddresses.toList() }
            .firstOrNull { it is Inet4Address && !it.isLoopbackAddress }
            ?.hostAddress
    }

    private fun showSensors() {
        val sensors = (getSystemService(SENSOR_SERVICE) as SensorManager)
            .getSensorList(Sensor.TYPE_ALL)
            .joinToString("\n") { "- ${it.name}" }
        output.text = "HW testy\n\n" +
            "1. Dotyk: přejeď prstem po celé ploše.\n" +
            "2. Audio: přehraj tón a nahraj hlas.\n" +
            "3. Kamera: přední i zadní náhled.\n\nSenzory:\n$sensors"
    }
}
