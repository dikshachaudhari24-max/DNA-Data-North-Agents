#include "temperaturewindow.h"

#include <QDoubleValidator>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QVBoxLayout>

TemperatureWindow::TemperatureWindow() : input(new QLineEdit(this)),
    convertButton(new QPushButton("Convert", this)), output(new QLabel("Ready", this)) {
    input->setObjectName("temperatureInput");
    input->setValidator(new QDoubleValidator(this));
    convertButton->setObjectName("convertButton");
    output->setObjectName("temperatureOutput");
    auto *layout = new QVBoxLayout(this);
    layout->addWidget(input);
    layout->addWidget(convertButton);
    layout->addWidget(output);
    connect(convertButton, &QPushButton::clicked, this, &TemperatureWindow::convert);
}

void TemperatureWindow::convert() {
    bool ok = false;
    const double fahrenheit = input->text().toDouble(&ok);
    if (!ok) {
        output->setText("Invalid temperature");
        return;
    }
    output->setText(QString::number((fahrenheit - 32.0) * 5.0 / 9.0, 'f', 1) + " °C");
}
