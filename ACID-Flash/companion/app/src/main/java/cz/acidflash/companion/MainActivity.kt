package cz.acidflash.companion

import android.app.Activity
import android.hardware.Sensor
import android.hardware.SensorManager
import android.os.Bundle
import android.widget.TextView

/** HW testy: výpis senzorů a pokyny k ručním testům. */
class MainActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val sensors = (getSystemService(SENSOR_SERVICE) as SensorManager)
            .getSensorList(Sensor.TYPE_ALL)
            .joinToString("\n") { "- ${it.name}" }
        val view = TextView(this)
        view.text = "ACID FLASH Companion – HW testy\n\n" +
            "1. Dotyk: přejeď prstem po celé ploše.\n" +
            "2. Audio: přehraj tón a nahraj hlas.\n" +
            "3. Kamera: přední i zadní náhled.\n\nSenzory:\n$sensors"
        view.setPadding(48, 48, 48, 48)
        setContentView(view)
    }
}
